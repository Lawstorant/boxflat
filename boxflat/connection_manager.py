# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

import yaml
import os.path
from .moza_command import *
from serial import Serial
from threading import Thread, Lock, Event
import time
from .hid_handler import MozaHidDevice
from .subscription import SubscriptionList, EventDispatcher, BlockingValue
from queue import SimpleQueue
from .serial_handler import SerialHandler
import re

CM_RETRY_COUNT=1
# how long ports opened on demand stay open while suspended
CM_RELEASE_DELAY=3
# devices that don't share a port with telemetry software and stay connected while suspended
CM_SUSPEND_EXEMPT = ["estop"]

HidDeviceMapping = {
    "base"       : MozaHidDevice.BASE,
    "handbrake"  : MozaHidDevice.HANDBRAKE,
    "hpattern"   : MozaHidDevice.HPATTERN,
    "sequential" : MozaHidDevice.SEQUENTIAL,
    "pedals"     : MozaHidDevice.PEDALS,
    "hub"        : MozaHidDevice.HUB,
    "stalks"     : MozaHidDevice.STALKS,
}

SerialDeviceMapping = {
    MozaHidDevice.BASE       : "base",
    MozaHidDevice.HANDBRAKE  : "handbrake",
    MozaHidDevice.HPATTERN   : "hpattern",
    MozaHidDevice.SEQUENTIAL : "sequential",
    MozaHidDevice.PEDALS     : "pedals",
    MozaHidDevice.HUB        : "hub",
    "gudsen_e-stop"          : "estop",
    MozaHidDevice.STALKS     : "stalks",
    "moza_.*_digital_dash"   : "dash",
}


class MozaSerialDevice():
    name: str
    path: str
    serial_handler: SerialHandler

    def __init__(self, name="", path="", handler=None):
        self.name = name
        self.path = path
        self.serial_handler = handler



class MozaConnectionManager(EventDispatcher):
    def __init__(self, serial_data_path: str, dry_run=False):
        super().__init__()

        self._serial_data = None
        self._dry_run = dry_run
        self._shutdown = Event()

        self._cycling = False
        self._old_cycling = False

        self._serial_devices: dict[str, MozaSerialDevice] = {}
        self._devices_lock = Lock()
        self._exclusive_access = Event()
        self._exclusive_access.set()

        with open(serial_data_path) as stream:
            try:
                self._serial_data = yaml.safe_load(stream)
            except yaml.YAMLError as exc:
                print(exc)
                self._shutdown.set()
                quit(1)

        self._device_ids: dict[str, int] = self._serial_data["device-ids"]

        # register events
        self._command_list: list[str] = []
        self._polling_list: list[str] = []
        for device in self._serial_data["commands"]:
            if self._device_ids[device] == -1:
                continue

            for command, data in self._serial_data["commands"][device].items():
                event_name = f"{device}-{command}"
                self._command_list.append(event_name)

                if data["read"] == -1:
                    continue

                self._polling_list.append(event_name)

        self._register_events(*self._polling_list)
        self._register_events("device-connected", "hid-device-connected")
        self._register_events("device-disconnected", "hid-device-disconnected")
        self._register_events("suspended")

        self._serial_lock = Lock()
        self._refresh_cont = Event()
        self._polling_thread_ref = None
        self._polling_lock = Lock()

        self._suspended = Event()
        self._last_transient_use = 0
        self._release_thread = None

        self._connected_subscriptions: dict[str, SubscriptionList] = {}
        self._connected_thread = None
        self._connected_lock = Lock()

        self._message_start= int(self._serial_data["message-start"])
        self._magic_value = int(self._serial_data["magic-value"])
        self._serial_path = "/dev/serial/by-id"
        # self._serial_path = "/dev/pts"


    def shutdown(self, *rest):
        self._dispatch("shutdown")
        self._shutdown.set()


    def device_discovery(self, *args):
        # print("\nDevice discovery...")
        if not os.path.exists(self._serial_path):
            # print("No devices found!")
            self._handle_devices({})
            return

        devices = []
        for device in os.listdir(self._serial_path):
            if device.lower().find("gudsen"):
                devices.append(os.path.join(self._serial_path, device))

        serial_devices: dict[str, MozaSerialDevice] = {}
        for path in devices:
            for part, name in SerialDeviceMapping.items():
                part = part.replace(" ", "_")
                if not re.search(part, path.lower()):
                    continue

                serial_devices[name] = MozaSerialDevice(name, path)
                # print(f"\"{name}\" found".title())

        self._handle_devices(serial_devices)
        # print("Device discovery end\n")


    def _handle_devices(self, new_devices: dict):
        with self._devices_lock:
            old_devices = self._serial_devices

        connected = [name for name in new_devices if name not in old_devices]
        disconnected = [name for name in old_devices if name not in new_devices]

        # creating a handler forks a process, keep it outside the lock
        handlers = {}
        for name in connected:
            if not self._suspended.is_set() or name in CM_SUSPEND_EXEMPT:
                handlers[name] = self._create_handler(new_devices[name])

        with self._devices_lock:
            for name, device in new_devices.items():
                if name in old_devices:
                    device.serial_handler = old_devices[name].serial_handler
                elif name in handlers and self._suspended.is_set() and name not in CM_SUSPEND_EXEMPT:
                    # suspended while the handler was being created
                    handlers[name].stop()
                else:
                    device.serial_handler = handlers.get(name)

            for name in disconnected:
                if old_devices[name].serial_handler is not None:
                    old_devices[name].serial_handler.stop()

            self._serial_devices = new_devices

        for name in connected:
            self._dispatch("device-connected", name)
            if name in HidDeviceMapping:
                self._dispatch("hid-device-connected", HidDeviceMapping[name])

        for name in disconnected:
            self._dispatch("device-disconnected", name)
            if name in HidDeviceMapping:
                self._dispatch("hid-device-disconnected", HidDeviceMapping[name])

        if len(new_devices) == 0 and self._refresh_cont.is_set():
            self.refresh_cont(False)

        elif len(new_devices) > 0 and not self._refresh_cont.is_set() and not self._suspended.is_set():
            self.refresh_cont(True)


    def _create_handler(self, device: MozaSerialDevice) -> SerialHandler:
        handler = SerialHandler(device.path, self._message_start, device.name)
        handler.subscribe(self._receive_data, device.name)
        return handler


    def set_suspended(self, suspended: bool) -> None:
        """
        Release serial ports so other software (telemetry) can use the devices.
        Commands sent while suspended open the needed port for a short time.
        Not thread-safe, callers must serialize.
        """
        if suspended == self._suspended.is_set():
            return

        if suspended:
            self._suspend()
        else:
            self._resume()

        self._dispatch("suspended", suspended)


    def _suspend(self) -> None:
        print("Releasing serial devices")
        self._suspended.set()
        self.refresh_cont(False)

        with self._devices_lock:
            self._close_handlers()


    def _resume(self) -> None:
        print("Reconnecting serial devices")

        # until _suspended is cleared, commands keep going through on-demand handlers
        while True:
            with self._devices_lock:
                missing = [d for d in self._serial_devices.values() if d.serial_handler is None]
                if not missing:
                    self._suspended.clear()
                    has_devices = len(self._serial_devices) > 0
                    break

            handlers = {device.name: self._create_handler(device) for device in missing}

            with self._devices_lock:
                for device in missing:
                    handler = handlers[device.name]
                    if device.serial_handler is None and self._serial_devices.get(device.name) is device:
                        device.serial_handler = handler
                    else:
                        handler.stop()

            # let reopened ports settle so the next presence check doesn't report devices as gone
            for handler in handlers.values():
                handler.wait_ready(1)

        if has_devices:
            self.refresh_cont(True)


    def _close_handlers(self) -> None:
        # call with _devices_lock held
        if not self._suspended.is_set():
            return

        for device in self._serial_devices.values():
            if device.serial_handler is None or device.name in CM_SUSPEND_EXEMPT:
                continue

            device.serial_handler.stop()
            device.serial_handler = None


    def _transient_handler(self, device: MozaSerialDevice) -> tuple[SerialHandler, bool]:
        with self._devices_lock:
            self._last_transient_use = time.monotonic()
            if not self._release_thread:
                self._release_thread = Thread(daemon=True, target=self._release_worker)
                self._release_thread.start()

            if device.serial_handler is not None:
                return device.serial_handler, False

        handler = self._create_handler(device)

        with self._devices_lock:
            if device.serial_handler is None and self._serial_devices.get(device.name) is device:
                device.serial_handler = handler
                return handler, True

            existing = device.serial_handler

        handler.stop()
        return existing, False


    def _release_worker(self) -> None:
        while self._suspended.is_set():
            time.sleep(0.5)
            with self._devices_lock:
                if time.monotonic() - self._last_transient_use < CM_RELEASE_DELAY:
                    continue

                self._release_thread = None
                self._close_handlers()
                return

        with self._devices_lock:
            self._release_thread = None


    def subscribe_connected(self, command: str, callback, *args):
        if not command in self._connected_subscriptions:
            self._connected_subscriptions[command] = SubscriptionList()
        self._connected_subscriptions[command].append(callback, *args)


    def refresh_cont(self, active: bool):
        if not active:
            self._refresh_cont.clear()
            return

        with self._polling_lock:
            self._refresh_cont.set()
            if self._polling_thread_ref is None or not self._polling_thread_ref.is_alive():
                self._polling_thread_ref = Thread(daemon=True, target=self._polling_thread)
                self._polling_thread_ref.start()


    def _polling_thread(self):
        while self._refresh_cont.is_set():
            time.sleep(2)

            for command in self._polling_list:
                if command.startswith("estop-receive"):
                    continue

                if self._event_sub_count(command) == 0:
                    continue

                # print("Polling data: " + command)
                self._get_setting(command, open_released=False)
                time.sleep(0.002)


    def _device_polling(self):
        time.sleep(1)
        while not self._shutdown.is_set():
            self.device_discovery()

            with self._connected_lock:
                lists = self._connected_subscriptions.copy()

            for command, subs in lists.items():
                value = self.get_setting(command, open_released=False)
                if value is None:
                    value = self.get_setting(command, open_released=False)
                if value is None:
                    value = -1

                # don't report devices as gone while ports are released
                if self._suspended.is_set():
                    break
                subs.call(value)

            time.sleep(3)
        self._connected_thread = None


    def set_cont_active(self, active: bool):
        if active:
            self._cont_active.set()
        else:
            self._cont_active.clear()


    def set_write_active(self, *args):
        if not self._connected_thread:
            self._connected_thread = Thread(daemon=True, target=self._device_polling)
            self._connected_thread.start()


    def get_device_id(self, device_type: str) -> int:
        id = int(self._serial_data["device-ids"][device_type])
        if device_type != "base" and device_type in self._serial_devices:
            id = int(self._serial_data["device-ids"]["main"])
        return id


    def _get_handler(self, name: str, fallback: str, open_released: bool, wait: bool) -> SerialHandler:
        with self._devices_lock:
            device = self._serial_devices.get(name)
            if device is None and fallback is not None:
                # print(f"Redirect {name} to {fallback}")
                device = self._serial_devices.get(fallback)

            if device is None:
                return None

            if not self._suspended.is_set() or device.name in CM_SUSPEND_EXEMPT:
                return device.serial_handler

            if not open_released:
                return None

        handler, created = self._transient_handler(device)

        # freshly opened port needs a moment before replies can be read
        if created and wait:
            handler.wait_ready(1)

        return handler


    def _receive_data(self, data: bytes, device_name: str):
        command, value = MozaCommand.value_from_response(
            data, device_name,
            self._serial_data["commands"],
            self._serial_data["ids-to-names"])

        if value is None or command is None:
            return

        # print(f"{command} received: {data.hex(":")}")
        self._dispatch(command, value)


    def _handle_command_v2(self, command_data: MozaCommand, rw: int, open_released=True) -> bytes:
        message = command_data.prepare_message(self._message_start, rw, self._magic_value)
        # only reads need the port open before sending, the reply is awaited right after
        wait = rw == MOZA_COMMAND_READ

        self._send(message, lambda: self._get_handler(command_data.device_type, "base", open_released, wait))
        self._send(message, lambda: self._get_handler("hub", None, open_released, wait))


    def _send(self, message: bytes, get_handler) -> None:
        # a handler can be closed between lookup and write, retry with a fresh one
        for _ in range(2):
            handler = get_handler()
            if handler is None or handler.write_bytes(message):
                return


    def _handle_setting(self, value, command_name: str, device_name: str, rw: int, open_released=True) -> bool:
        command = MozaCommand()
        command.set_data_from_name(command_name, self._serial_data["commands"], device_name)
        command.device_id = self.get_device_id(command.device_type)

        if command.device_id == -1:
            print("Invalid Device ID")
            return

        if rw == MOZA_COMMAND_WRITE and command.write_group == -1:
            print("Command doesn't support WRITE operation: " + command_name)
            return

        elif rw == MOZA_COMMAND_READ and command.read_group == -1:
            print("Command doesn't support READ operation: " + command_name)
            return

        command.set_payload(value)
        self._handle_command_v2(command, rw, open_released)


    def _split_name(self, command_name: str) -> tuple[str, str]:
        if command_name not in self._command_list:
            print(f"Command not found: {command_name}")
            return "", ""

        device_name = command_name.split("-", maxsplit=1)[0]
        command_name = command_name.split("-", maxsplit=1)[1]
        return command_name, device_name


    def set_setting(self, value, command_name: str, exclusive=False):
        self._exclusive_access.wait()
        if exclusive:
            self._exclusive_access.clear()
            time.sleep(0.005)

        name, device = self._split_name(command_name)
        if name == "":
            return
        self._handle_setting(value, name, device, MOZA_COMMAND_WRITE)

        if exclusive:
            self._exclusive_access.set()

        # if self.get_setting(command_name) != value:
        #     self._handle_setting(value, name, device, MOZA_COMMAND_WRITE)


    def get_setting(self, command_name: str, exclusive=False, custom_value=1, open_released=True):
        self._exclusive_access.wait()
        if exclusive:
            self._exclusive_access.clear()
            time.sleep(0.005)

        value = BlockingValue()

        sub = self.subscribe_once(command_name, value.set_value)
        self._get_setting(command_name, exclusive, custom_value, open_released)
        response = value.get_value_no_clear()

        if response is None:
            self._remove_subscription(command_name, sub)

        if exclusive:
            time.sleep(0.01)
            self._exclusive_access.set()

        return response


    def _get_setting(self, command_name: str, exclusive=False, custom_value=1, open_released=True):
        name, device = self._split_name(command_name)
        if name == "":
            return
        self._handle_setting(custom_value, name, device, MOZA_COMMAND_READ, open_released)


    def cycle_wheel_id(self, old=False) -> int:
        if old:
            self._old_cycling = True
        else:
            self._cycling = True

        if not (self._old_cycling and self._cycling):
            return 0

        self._old_cycling = False
        self._cycling = False

        with self._devices_lock:
            wid = self._serial_data["device-ids"]["wheel"] - 2

            if wid < self._serial_data["device-ids"]["base"]:
                wid = self._serial_data["device-ids"]["pedals"] - 2

            self._serial_data["device-ids"]["wheel"] = wid

            # print(f"Cycling wheel id. New id: {wid}")
            return wid


    def get_command_data(self) -> dict[str, dict]:
        return self._serial_data["commands"]
