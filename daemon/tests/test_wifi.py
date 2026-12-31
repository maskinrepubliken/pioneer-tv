"""Joining a saved network by itself (sysinfo.wifi_auto), against a made-up nmcli."""
import asyncio
import unittest
from unittest import mock

from pioneertv import sysinfo


class WifiAuto(unittest.IsolatedAsyncioTestCase):
    def nmcli(self, active=False):
        calls = []

        async def run(*cmd, timeout=8.0, stdin=None):
            calls.append(cmd)
            args = cmd[1:]
            if "list" in args and "wifi" in args:
                return 0, f"{'*' if active else ' '}:Storken:40:WPA2\n :iPhone\\: Katrin:70:WPA2\n :Grannen:90:WPA2\n"
            if args[:4] == ("-t", "-f", "NAME,TYPE", "connection"):
                return 0, "Storken:802-11-wireless\nKatrins telefon:802-11-wireless\nWired:802-3-ethernet\n"
            if args[:2] == ("-g", "802-11-wireless.ssid"):
                return 0, {"Storken": "Storken", "Katrins telefon": "iPhone\\: Katrin"}[args[-1]] + "\n"
            if args[:2] == ("-g", "connection.autoconnect-priority"):
                return 0, "10\n"
            return 0, ""
        return calls, run

    async def test_joins_the_strongest_saved_network_in_range(self):
        calls, run = self.nmcli()
        with mock.patch.object(sysinfo, "run", run), mock.patch.object(asyncio, "sleep", mock.AsyncMock()):
            nets, joined = await sysinfo.wifi_auto()
        self.assertEqual(joined, "iPhone: Katrin")
        self.assertIn(("nmcli", "connection", "up", "id", "Katrins telefon"), calls)
        self.assertFalse(next(n for n in nets if n["ssid"] == "Grannen")["known"])

    async def test_nothing_when_one_is_joined(self):
        calls, run = self.nmcli(active=True)
        with mock.patch.object(sysinfo, "run", run), mock.patch.object(asyncio, "sleep", mock.AsyncMock()):
            _, joined = await sysinfo.wifi_auto()
        self.assertIsNone(joined)
        self.assertFalse(any(c[1:3] == ("connection", "up") for c in calls))
