"""The sniffer: CAN, CAN FD and NMEA 2000, with DBC decoding.

- frame.py   one frame, whatever adapter or log it came from
- bus.py     opening any adapter, classic or FD, listen-only by default
- decode.py  DBC (cantools) and NMEA 2000 (nmea2000) decoding
- logs.py    candump .log and Yacht Devices RAW files
- engine.py  the background reader and the per-ID / per-message tables

scripts/can_sniff.py prints from the engine; the GUI will show it.
"""
