import unittest

from app.device_name import describe

CHROME_ANDROID = "Mozilla/5.0 (Linux; Android 16; Pixel 10 Pro XL) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"
SAFARI_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
EDGE_WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0"
CHROME_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"


class DeviceNameTests(unittest.TestCase):
    def test_browsers(self):
        self.assertEqual(describe(CHROME_ANDROID), "Chrome on Android")
        self.assertEqual(describe(SAFARI_IPHONE), "Safari on iPhone")
        self.assertEqual(describe(FIREFOX_LINUX), "Firefox on Linux")
        self.assertEqual(describe(EDGE_WINDOWS), "Edge on Windows")
        self.assertEqual(describe(CHROME_MAC), "Chrome on macOS")

    def test_android_app(self):
        self.assertEqual(describe("Candlr Android (Pixel 10 Pro XL)"), "Candlr Android (Pixel 10 Pro XL)")

    def test_unknown(self):
        self.assertEqual(describe(""), "Unknown device")
        self.assertEqual(describe("curl/8.0"), "Unknown device")


if __name__ == "__main__":
    unittest.main()
