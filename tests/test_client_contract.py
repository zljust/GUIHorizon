"""Keep the phone's resources and wire protocol in sync without an Android SDK."""

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from guihorizon_server.service import DEMO_TASK, TaskInbox, serve

APP = Path(__file__).resolve().parents[1] / "guihorizon_client/android/app/src/main"
ANDROID = "{http://schemas.android.com/apk/res/android}"


class ClientContractTests(unittest.TestCase):
    def test_demo_resource_is_accepted_only_in_demo_mode(self):
        strings = ET.parse(APP / "res/values/strings.xml")
        task = strings.findtext("string[@name='demo_text']")
        self.assertEqual(task, DEMO_TASK)
        inbox = TaskInbox("demo")
        submitted = inbox.submit(task)
        self.assertEqual(inbox.take(timeout=0).id, submitted)
        with self.assertRaises(ValueError):
            TaskInbox("device").submit(task)

    def test_launcher_and_permission_scope(self):
        manifest = ET.parse(APP / "AndroidManifest.xml")
        application = manifest.find("application")
        self.assertEqual(application.get(ANDROID + "label"), "@string/app_name")
        strings = ET.parse(APP / "res/values/strings.xml")
        self.assertEqual(strings.findtext("string[@name='app_name']"), "GUIHorizon")
        self.assertEqual(
            [p.get(ANDROID + "name") for p in manifest.findall("uses-permission")],
            ["android.permission.INTERNET"],
        )
        self.assertEqual(application.get(ANDROID + "allowBackup"), "false")
        self.assertEqual(
            [d.get(ANDROID + "mimeType") for d in application.findall(".//data")],
            ["text/plain"],
        )

    def test_loopback_only(self):
        security = ET.parse(APP / "res/xml/network_security.xml")
        self.assertEqual(security.find("base-config").get("cleartextTrafficPermitted"), "false")
        with serve(TaskInbox("demo"), port=0) as server:
            host, _ = server.server_address
            self.assertEqual(host, "127.0.0.1")
            self.assertEqual([d.text for d in security.findall(".//domain")], [host])
        source = (APP / "java/io/guihorizon/client/TaskClient.java").read_text(encoding="utf-8")
        self.assertIn(f'"http://{host}:8765/v1/tasks"', source)
        self.assertIn("setInstanceFollowRedirects(false)", source)
