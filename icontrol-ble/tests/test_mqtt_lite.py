"""The small MQTT client against a simulated broker: packet layout, input and output, keepalive and connection loss."""
import ssl
import time
import unittest
from unittest import mock

import mqtt_lite
from mqtt_lite import MqttClient, MqttError
from simulation import Broker, wait_for


class LengthTest(unittest.TestCase):
    def test_remaining_length_spec_limits(self):
        cases = {0: "00", 127: "7f", 128: "8001", 16383: "ff7f", 16384: "808001", 2097151: "ffff7f",
                  2097152: "80808001", 268435455: "ffffff7f"}
        for number, hex_text in cases.items():
            with self.subTest(number=number):
                self.assertEqual(mqtt_lite.encode_length(number).hex(), hex_text)
                self.assertEqual(mqtt_lite.decode_length(b"\x30" + bytes.fromhex(hex_text)),
                                 (number, len(hex_text) // 2))
        with self.assertRaises(ValueError):
            mqtt_lite.encode_length(268435456)

    def test_incomplete_and_invalid_length(self):
        self.assertIsNone(mqtt_lite.decode_length(b"\x30"))
        self.assertIsNone(mqtt_lite.decode_length(b"\x30\x80"))
        with self.assertRaises(MqttError):
            mqtt_lite.decode_length(b"\x30\x80\x80\x80\x80\x01")

    def test_connect_packet_byte_for_byte(self):
        client = MqttClient("x", client_id="c1", keepalive=60)
        self.assertEqual(client.connect_packet().hex(), "100e" + "00044d515454" + "04" + "02" + "003c" + "00026331")
        client = MqttClient("x", client_id="c", username="u", password="p", keepalive=30, will=("w", "bye", True))
        # Flags: username 0x80, password 0x40, will retain 0x20, will 0x04, clean session 0x02
        self.assertEqual(client.connect_packet().hex(), "101b" + "00044d515454" + "04" + "e6" + "001e" + "000163"
                         + "000177" + "0003627965" + "000175" + "000170")

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            MqttClient("x", password="secret")
        with self.assertRaises(ValueError):
            MqttClient("x", keepalive=70000)
        client = MqttClient("x")
        for topic in ("", "a/+/b", "a/#", "a\x00b"):
            with self.assertRaises(ValueError):
                mqtt_lite.check_topic(topic)
        with self.assertRaises(MqttError):
            client.publish("a/b", "x")


class BrokerTest(unittest.TestCase):
    def setUp(self):
        self.broker = Broker()
        self.addCleanup(self.broker.close)
        self.clients = []

    def client(self, **kwargs):
        kwargs.setdefault("client_id", "test")
        client = MqttClient("127.0.0.1", self.broker.port, connect_timeout=3, **kwargs)
        self.clients.append(client)
        self.addCleanup(client.close)
        return client

    def pump(self, client, condition, text, timeout=5):
        def step():
            client.service()
            return condition()
        return wait_for(step, timeout, text)

    def test_connect_with_username_will_and_keepalive(self):
        client = self.client(client_id="icontrol-x", username="user", password="p\u00e4ss", keepalive=45,
                             will=("prefix/status", "offline", True))
        client.connect()
        self.assertTrue(client.connected)
        (info,) = self.broker.connections
        self.assertEqual((info["protocol"], info["level"], info["client_id"], info["keepalive"], info["clean"]),
                         ("MQTT", 4, "icontrol-x", 45, True))
        self.assertEqual((info["username"], info["password"]), ("user", "p\u00e4ss"))
        self.assertEqual(info["will"], {"topic": "prefix/status", "payload": "offline"})
        self.assertTrue(info["will_retain"])

    def test_connect_without_username_and_will(self):
        client = self.client()
        client.connect()
        (info,) = self.broker.connections
        self.assertEqual((info["username"], info["password"], info["will"]), (None, None, None))

    def test_connack_rejection_names_the_reason(self):
        self.broker.connack_code = 4
        client = self.client(username="u", password="wrong")
        with self.assertRaisesRegex(MqttError, "username or password"):
            client.connect()
        self.assertFalse(client.connected)

    def test_no_broker_is_an_oserror(self):
        port = self.broker.port
        self.broker.close()
        with self.assertRaises(OSError):
            MqttClient("127.0.0.1", port, connect_timeout=1).connect()

    def test_publish_with_and_without_retain_and_large_packets(self):
        client = self.client()
        client.connect()
        client.publish("a/status", "online", True)
        client.publish("a/event", "x", False)
        # 127 and 128 bytes (limit of the first length byte), 5 kB and 20 kB (three length bytes from 16384).
        for size in (100, 127, 128, 5000, 20000):
            client.publish(f"a/large{size}", "é" * (size // 2) + "x" * (size % 2), True)
        self.pump(client, lambda: len(self.broker.topics()) == 7, "all packets at the broker")
        self.assertEqual(self.broker.topics("a/status")[0]["retain"], True)
        self.assertEqual(self.broker.topics("a/event")[0]["retain"], False)
        self.assertEqual(self.broker.retained["a/status"], "online")
        for size in (100, 127, 128, 5000, 20000):
            self.assertEqual(self.broker.last(f"a/large{size}"), "é" * (size // 2) + "x" * (size % 2))
        # An empty retained payload deletes the value, like on a real broker.
        client.publish("a/status", "", True)
        self.pump(client, lambda: "a/status" not in self.broker.retained, "empty retained value")

    def test_subscribe_and_incoming_messages(self):
        client = self.client()
        client.connect()
        client.subscribe("prefix/set/#")
        self.pump(client, lambda: not client.pending_subscribe, "SUBACK")
        self.assertEqual(self.broker.connections[0]["subscriptions"], ["prefix/set/#"])
        self.broker.send("prefix/set/number/temp_day", "24")
        self.broker.send("prefix/set/switch/outlet_o4", b"ON", qos=1)
        self.broker.send("prefix/set/number/x", "1", retain=True)
        messages = []
        self.pump(client, lambda: messages.extend(client.pop_messages()) or len(messages) == 3, "three messages")
        self.assertEqual([(m.topic, m.payload, m.retain, m.qos) for m in messages],
                         [("prefix/set/number/temp_day", b"24", False, 0),
                          ("prefix/set/switch/outlet_o4", b"ON", False, 1),
                          ("prefix/set/number/x", b"1", True, 0)])
        wait_for(lambda: self.broker.pubacks == [77], 5, "PUBACK for QoS 1")

    def test_retained_values_arrive_after_subscribing_with_retain_flag(self):
        self.broker.retained["prefix/set/number/temp_day"] = "30"
        client = self.client()
        client.connect()
        client.subscribe("prefix/set/#")
        messages = []
        self.pump(client, lambda: messages.extend(client.pop_messages()) or messages, "retained message")
        self.assertEqual((messages[0].payload, messages[0].retain), (b"30", True))

    def test_rejected_subscription(self):
        self.broker.suback_code = 0x80
        client = self.client()
        client.connect()
        client.subscribe("a/#")
        with self.assertRaisesRegex(MqttError, "subscription"):
            self.pump(client, lambda: False, "SUBACK")
        self.assertFalse(client.connected)

    def test_packet_arrives_in_single_bytes(self):
        client = self.client()
        client.connect()
        packet = bytes([0x30]) + mqtt_lite.encode_length(2 + 3 + 300) + mqtt_lite.text("a/b") + b"x" * 300
        for byte in packet:
            client.inbuf += bytes([byte])
            client.parse()
        (message,) = client.pop_messages()
        self.assertEqual((message.topic, message.payload), ("a/b", b"x" * 300))
        # Two packets in one chunk.
        client.inbuf += packet + packet
        client.parse()
        self.assertEqual(len(client.pop_messages()), 2)

    def test_qos2_and_invalid_packets_drop_the_connection(self):
        for packet in (bytes([0x34, 0x06]) + mqtt_lite.text("a") + b"\x00\x01" + b"x",
                      bytes([0x36, 0x03]) + b"\x00\x01a", b"\x30\x80\x80\x80\x80\x01"):
            with self.subTest(packet=packet.hex()):
                client = self.client()
                client.connect()
                client.inbuf += packet
                with self.assertRaises(MqttError):
                    client.parse()
                self.assertFalse(client.connected)

    def test_keepalive_sends_pingreq_and_stays_connected(self):
        client = self.client(keepalive=1)
        client.connect()
        self.pump(client, lambda: self.broker.pings >= 2, "two PINGREQ")
        self.assertTrue(client.connected)

    def test_keepalive_pings_even_during_ongoing_publishes(self):
        """Regular QoS 0 publishes do not replace the PINGREQ: without a ping the broker would never answer."""
        client = self.client(keepalive=1)
        client.connect()
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            client.publish("t/state", "x")
            client.service()
            time.sleep(0.05)
        self.assertTrue(client.connected)
        self.assertGreaterEqual(self.broker.pings, 2)

    def test_keepalive_timeout_without_reply(self):
        self.broker.ping_reply = False
        client = self.client(keepalive=1)
        client.connect()
        start = time.monotonic()
        with self.assertRaisesRegex(MqttError, "Keepalive"):
            self.pump(client, lambda: False, "keepalive error", timeout=6)
        self.assertGreaterEqual(time.monotonic() - start, 1.4)
        self.assertFalse(client.connected)

    def test_keepalive_zero_disables_monitoring(self):
        client = self.client(keepalive=0)
        client.connect()
        client.service()
        self.assertEqual(self.broker.pings, 0)

    def test_connection_loss_is_reported(self):
        client = self.client()
        client.connect()
        self.broker.cut()
        with self.assertRaises(MqttError):
            self.pump(client, lambda: False, "loss")
        self.assertFalse(client.connected)
        with self.assertRaises(MqttError):
            client.publish("a/b", "x")

    def test_disconnect_is_clean_and_does_not_trigger_the_will(self):
        client = self.client(will=("a/status", "offline", True))
        client.connect()
        client.publish("a/status", "online", True)
        client.disconnect()
        wait_for(lambda: self.broker.connections[0]["closed"], 5, "connection closed")
        self.assertTrue(self.broker.connections[0]["clean_exit"])
        self.assertEqual(self.broker.last("a/status"), "online")
        self.assertFalse(any(n["will"] for n in self.broker.topics()))

    def test_abort_triggers_will(self):
        client = self.client(will=("a/status", "offline", True))
        client.connect()
        client.close()
        wait_for(lambda: any(n["will"] for n in self.broker.topics()), 5, "Will")
        self.assertEqual(self.broker.retained["a/status"], "offline")

    def test_reconnect_with_the_same_object(self):
        client = self.client()
        client.connect()
        self.broker.cut()
        with self.assertRaises(MqttError):
            self.pump(client, lambda: False, "loss")
        client.connect()
        client.publish("a/b", "x")
        self.pump(client, lambda: self.broker.topics("a/b"), "message after reconnect")
        self.assertEqual(self.broker.connection_count(), 2)

    def test_tls_wraps_the_socket_with_server_name_and_ca(self):
        calls = []

        class Context:
            def wrap_socket(self, sock, server_hostname=None):
                calls.append(server_hostname)
                return sock

        with mock.patch.object(ssl, "create_default_context", side_effect=lambda cafile=None: (
                calls.append(cafile), Context())[1]):
            client = self.client(tls=True, cafile="/etc/icontrol/ca.pem")
            client.connect()
        self.assertEqual(calls, ["/etc/icontrol/ca.pem", "127.0.0.1"])
        self.assertTrue(client.connected)


if __name__ == "__main__":
    unittest.main()
