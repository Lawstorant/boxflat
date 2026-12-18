# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

import multiprocessing as mp
mp.set_start_method("fork")

from threading import Thread, Lock
from multiprocessing import Process, Queue, Event
from multiprocessing.connection import wait
from serial import Serial
from boxflat.subscription import SimpleEventDispatcher
from time import sleep

from boxflat.moza_command import MozaCommand

# max time for pending writes to reach the device when stopping
SERIAL_STOP_TIMEOUT=1
# max time for the serial process to close the port and exit after shutdown
SERIAL_EXIT_TIMEOUT=2


class SerialHandler(SimpleEventDispatcher):
    def __init__(self, serial_path: str, msg_start: int, device_name: str):
        super().__init__()
        self._read_queue = Queue()
        self._text_read_queue = Queue()
        self._write_queue = Queue()

        self._serial_available = Event()
        self._shutdown = Event()
        self._stopping = Event()
        self._write_lock = Lock()

        self._serial_path = serial_path
        self._message_start = msg_start
        self._device_name = device_name
        self._serial = None
        self._reconnect_lock = Lock()

        Thread(target=self._notification_handler, daemon=True).start()
        self._process = Process(target=self._thread_spawner, daemon=True)
        self._process.start()


    def stop(self):
        # pending writes are sent before the port gets closed
        with self._write_lock:
            if self._stopping.is_set():
                return
            self._stopping.set()
            self._write_queue.put(None)

        Thread(target=self._finish_stop, daemon=True).start()


    def _finish_stop(self):
        self._shutdown.wait(SERIAL_STOP_TIMEOUT)
        self._serial_available.clear()
        self._shutdown.set()

        # a child stuck in a blocking write or deadlocked after fork would keep the port open
        if not self._process_exited(SERIAL_EXIT_TIMEOUT):
            print(f"\"{self._device_name}\" serial process not responding, terminating")
            self._process.terminate()

            if not self._process_exited(SERIAL_EXIT_TIMEOUT):
                self._process.kill()

        self._process.join()


    def _process_exited(self, timeout: float) -> bool:
        # is_alive() misreports a child reaped by another thread (e.g. Process.start() cleanup)
        return len(wait([self._process.sentinel], timeout)) > 0


    def wait_ready(self, timeout: float) -> bool:
        return self._serial_available.wait(timeout)


    def write_bytes(self, message: bytes) -> bool:
        if message is None:
            return True

        with self._write_lock:
            if self._stopping.is_set():
                return False
            self._write_queue.put(message)
        return True


    def _notification_handler(self):
        while not self._shutdown.is_set():
            try:
                response = self._read_queue.get(timeout=0.3)
            except:
                continue
            self._dispatch(response)


    def _serial_loader(self) -> None:
        self._serial_available.clear()
        self._serial = None

        while self._serial is None and not self._shutdown.is_set() and not self._stopping.is_set():
            try:
                self._serial = Serial(self._serial_path, baudrate=115200, exclusive=False, timeout=0.5)
                # print(f"Serial connection established for {self._device_name}")
            except:
                self._serial = None
                sleep(0.2)

        if self._serial is not None:
            self._serial_available.set()


    def _reconnect(self, failed_serial) -> None:
        """
        Reopen the port after an I/O error. Both the read and write threads
        can hit the same dead port, so only the first one to get here does
        the reconnect; the other sees the port was already replaced.
        """
        with self._reconnect_lock:
            if self._serial is not failed_serial:
                return

            try:
                failed_serial.close()
            except:
                pass

            # Avoid a tight open/fail loop if the port reopens but stays broken
            sleep(0.2)
            self._serial_loader()

            try:
                self._serial.reset_input_buffer()
            except:
                pass


    def _thread_spawner(self) -> None:
        self._serial_loader()
        if self._serial is None:
            self._shutdown.set()
            return

        print(f"\"{self._device_name}\" connected")
        self._serial.reset_output_buffer()
        self._serial.reset_input_buffer()

        p1 = Thread(target=self._serial_read_handler, daemon=True, name="serial-read")
        p2 = Thread(target=self._serial_write_handler, daemon=True, name="serial-write")

        p1.start()
        p2.start()

        p1.join()
        p2.join()

        try:
            self._serial.close()
        except:
            pass
        print(f"\"{self._device_name}\" disconnected")


    def _serial_read_handler(self):
        start = bytes([self._message_start])

        while not self._shutdown.is_set():
            if not self._serial_available.wait(timeout=0.1):
                continue

            serial = self._serial
            try:
                if serial.read(1) != start:
                    continue

                payload_length = int().from_bytes(serial.read(1))
                if not 2 <= payload_length <= 11:
                    continue

                self._read_queue.put(serial.read(payload_length + 2))

            except:
                # The port is dead (e.g. USB reset after suspend/resume).
                # Retrying the read immediately would spin at 100% CPU, as
                # a hung-up tty is always "ready" but returns no data.
                self._reconnect(serial)


    def _serial_write_handler(self):
        data = None
        while not self._shutdown.is_set():
            try:
                data = self._write_queue.get(timeout=0.3)
            except:
                continue

            if data is None:
                self._shutdown.set()
                return

            # print(f"{self._device_name} writing: {data.hex(":")}")
            serial = self._serial
            try:
                serial.write(data)
            except:
                self._reconnect(serial)
