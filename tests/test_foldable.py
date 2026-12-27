import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mirror import Mirror
from orientation import active_display, phone_frame_crop
from usb_input import InputBridge, TOUCHSCREEN_STATE_CONTACT


def panels(lit):
    """An iPhone Duo reply: 1 is the cover, 2 the inner panel."""
    return {'displays': [
        {'displayId': 1, 'primary': True, 'external': False, 'active': lit == 1, 'uniqueId': 'cover',
         'currentOrientation': 'rot0', 'currentMode': {'size': [1398.0, 2034.0]}},
        {'displayId': 2, 'primary': False, 'external': False, 'active': lit == 2, 'uniqueId': 'inner',
         'currentOrientation': 'rot90', 'currentMode': {'size': [2007.0, 2853.0]}},
        {'displayId': 3, 'primary': False, 'external': True, 'active': True},
    ]}


class SelectionTests(unittest.TestCase):
    def test_picks_the_lit_built_in_panel(self):
        self.assertEqual(active_display(panels(1))['displayId'], 1)
        self.assertEqual(active_display(panels(2))['displayId'], 2)
        self.assertIsNone(active_display(panels(None)))
        backlight_only = panels(None)
        backlight_only['displays'][0]['backlightState'] = 'off'
        backlight_only['displays'][1]['backlightState'] = 'activeOn'
        self.assertEqual(active_display(backlight_only)['displayId'], 2)

    def test_crops_padding_at_full_and_reduced_size(self):
        self.assertEqual(phone_frame_crop(2016, 2864, (2007, 2853)), (2007, 2853, '2007x2853+0+0'))
        self.assertEqual(phone_frame_crop(1408, 2048, (2007, 2853), scaled=True), (1408, 2002, '1408x2002+0+0'))


class InnerPanelTests(unittest.IsolatedAsyncioTestCase):
    async def test_touch_goes_to_the_inner_touchscreen_and_view_is_rotated(self):
        hid = MagicMock(connect=AsyncMock(), send_touchscreen=AsyncMock(), list_connected_services=AsyncMock(
            return_value={'connectedServices': [{'_ServiceID': 257, 'displayUUID': 'cover'},
                                                {'_ServiceID': 258, 'displayUUID': 'inner'}]}))
        send = hid.send_touchscreen
        bridge = InputBridge(object(), '/unused', display=panels(2)['displays'][1])
        with patch('usb_input.UniversalHIDServiceService', return_value=hid):
            await bridge.ensure_hid()
        await bridge.hid.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, 1, 2)
        send.assert_awaited_once_with(TOUCHSCREEN_STATE_CONTACT, 1, 2, service_id=258)
        await bridge.load_display_size()
        self.assertEqual((bridge.display_size, bridge.device_orientation), ((2007, 2853), 4))


class FollowTests(unittest.IsolatedAsyncioTestCase):
    async def follow(self, updates, confirmed):
        mirror = Mirror(MagicMock())
        mirror.bridge = MagicMock(display=None)
        async def stream(*_):
            for lit in updates:
                yield panels(lit)
            raise asyncio.CancelledError  # The session ends.
        info = MagicMock()
        info.__aenter__ = AsyncMock(return_value=MagicMock(stream_invoke=stream))
        info.__aexit__ = AsyncMock(return_value=False)
        with patch('pymobiledevice3.remote.core_device.device_info.DeviceInfoService', return_value=info), \
                patch('mirror.asyncio.sleep', AsyncMock()), \
                patch.object(mirror, 'find_display', AsyncMock(return_value=active_display(panels(confirmed)))):
            try:
                await mirror.follow_display(None, 1)
            except asyncio.CancelledError:
                pass
        return mirror.display_changed

    async def test_switches_after_an_unfold_but_not_for_a_glitch_or_sleep(self):
        self.assertTrue(await self.follow([1, 2], confirmed=2))
        self.assertFalse(await self.follow([1, 2], confirmed=1))
        self.assertFalse(await self.follow([1, None], confirmed=None))

    async def test_panel_change_reconnects_without_the_retry_button(self):
        mirror = Mirror(MagicMock(root=Path('/tmp')))
        mirror.window = MagicMock(status=AsyncMock(), wait_retry=AsyncMock())
        mirror.window.player.poll.return_value = None
        attempts = []
        async def attempt():
            attempts.append(1)
            if len(attempts) == 1:
                mirror.display_changed, mirror.error = True, 'display-changed'
            else:
                mirror.shutdown_event.set()
        server = MagicMock(wait_closed=AsyncMock())
        with patch.object(mirror, 'run_attempt', attempt), \
                patch('mirror.asyncio.start_unix_server', AsyncMock(return_value=server)):
            await asyncio.wait_for(mirror.run(), 5)
        self.assertEqual(len(attempts), 2)
        mirror.window.wait_retry.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
