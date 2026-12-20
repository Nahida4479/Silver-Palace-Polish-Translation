import argparse
import time

from server import db


def main():
    parser = argparse.ArgumentParser(description="Panel autora: kolejka tłumaczeń na serwerze")
    sub = parser.add_subparsers(dest="cmd", required=True)
    show = sub.add_parser("list", help="pokaż wpisy o danym statusie")
    show.add_argument("--status", default="review", choices=["queued", "ready", "translated", "review", "released", "rejected"])
    show.add_argument("--limit", type=int, default=50)
    sub.add_parser("approve", help="zatwierdź do DeepL bez progu zgłoszeń").add_argument("hashes", nargs="+")
    sub.add_parser("reject", help="odrzuć wpisy (spam)").add_argument("hashes", nargs="+")
    manual = sub.add_parser("set", help="ręczne tłumaczenie (ma pierwszeństwo nad DeepL)")
    manual.add_argument("hash")
    manual.add_argument("text")
    sub.add_parser("run", help="przetłumacz i wyślij dispatch teraz")
    args = parser.parse_args()

    db.init()
    now = time.time()
    if args.cmd == "run":
        from server.app import work_once
        return work_once()
    with db.connect() as con:
        if args.cmd == "list":
            rows = con.execute(
                "SELECT hash, namespace, key, source, text FROM strings WHERE status = ? ORDER BY created LIMIT ?",
                (args.status, args.limit),
            )
            for r in rows:
                print(f"{r['hash']}  [{r['namespace']}/{r['key']}]\n  EN: {r['source']!r}\n  PL: {r['text']!r}")
        elif args.cmd == "approve":
            cur = con.executemany(
                "UPDATE strings SET status = 'ready', updated = ? WHERE hash = ? AND status IN ('queued', 'review', 'rejected')",
                [(now, h) for h in args.hashes],
            )
            print(f"Zatwierdzono {cur.rowcount}")
        elif args.cmd == "reject":
            cur = con.executemany(
                "UPDATE strings SET status = 'rejected', updated = ? WHERE hash = ? AND status != 'released'",
                [(now, h) for h in args.hashes],
            )
            print(f"Odrzucono {cur.rowcount}")
        elif args.cmd == "set":
            cur = con.execute(
                "UPDATE strings SET status = 'translated', text = ?, origin = 'manual', updated = ? WHERE hash = ?",
                (args.text, now, args.hash),
            )
            print("Zapisano" if cur.rowcount else "Nie ma takiego hasha")


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    main()
