#!/usr/bin/env python3
"""CLI для управления 16-канальным RS-485 релейным модулем.

Примеры::

    python scripts/relay16_control.py -p /dev/ttyUSB0 status
    python scripts/relay16_control.py -p /dev/ttyUSB0 on 1 3 5
    python scripts/relay16_control.py -p /dev/ttyUSB0 off 1
    python scripts/relay16_control.py -p /dev/ttyUSB0 toggle 2
    python scripts/relay16_control.py -p /dev/ttyUSB0 all-on
    python scripts/relay16_control.py -p /dev/ttyUSB0 all-off
    python scripts/relay16_control.py -p /dev/ttyUSB0 pulse 4 2.5
"""

from __future__ import annotations

import argparse
import sys

from a4aia04 import Relay16


def print_states(relay: Relay16) -> None:
    states = relay.states()
    for i, state in enumerate(states, start=1):
        mark = "[x]" if state else "[ ]"
        print(f"Реле {i:2d}: {mark} {'ВКЛ' if state else 'выкл'}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Управление 16-канальным RS-485 релейным модулем",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-p", "--port", required=True, help="COM-порт, например /dev/ttyUSB0 или COM3")
    parser.add_argument("--baud", type=int, default=9600, help="скорость RS-485")
    parser.add_argument("-a", "--address", type=int, default=2, help="Modbus-адрес модуля")
    parser.add_argument("-n", "--channels", type=int, default=16, help="число реле на модуле")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="показать состояние всех реле")

    p = sub.add_parser("on", help="включить реле (список номеров)")
    p.add_argument("channels", nargs="+", type=int)

    p = sub.add_parser("off", help="выключить реле (список номеров)")
    p.add_argument("channels", nargs="+", type=int)

    p = sub.add_parser("toggle", help="переключить реле (список номеров)")
    p.add_argument("channels", nargs="+", type=int)

    sub.add_parser("all-on", help="включить все реле")
    sub.add_parser("all-off", help="выключить все реле")

    p = sub.add_parser("pulse", help="включить реле на N секунд и выключить")
    p.add_argument("channel", type=int)
    p.add_argument("seconds", type=float)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    relay = Relay16(args.port, baudrate=args.baud, address=args.address, channels=args.channels)
    try:
        if args.command == "status":
            print_states(relay)
        elif args.command == "on":
            for ch in args.channels:
                relay.on(ch)
            print_states(relay)
        elif args.command == "off":
            for ch in args.channels:
                relay.off(ch)
            print_states(relay)
        elif args.command == "toggle":
            for ch in args.channels:
                relay.toggle(ch)
            print_states(relay)
        elif args.command == "all-on":
            relay.all_on()
            print("Все реле включены")
        elif args.command == "all-off":
            relay.all_off()
            print("Все реле выключены")
        elif args.command == "pulse":
            relay.pulse(args.channel, args.seconds)
            print(f"Реле {args.channel} было замкнуто на {args.seconds:g} с")
        return 0
    finally:
        relay.close()


if __name__ == "__main__":
    sys.exit(main())
