"""CLI: `oncoprecision-lab demo|truth-matrix|routes|audit`."""
from __future__ import annotations

import argparse
import sys

from . import INTENDED_USE


def main(argv=None):
    ap = argparse.ArgumentParser(prog="oncoprecision-lab", description=INTENDED_USE)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="Ejecuta el protocolo completo sobre datos SINTÉTICOS (verificación técnica)")
    d.add_argument("--workdir", default="./oncoprecision_run")
    d.add_argument("--n-a", type=int, default=48)
    d.add_argument("--n-b", type=int, default=12)
    d.add_argument("--seed", type=int, default=0)
    d.add_argument("--n-boot", type=int, default=150)
    sub.add_parser("truth-matrix", help="Imprime la matriz de verdad técnica (3 ejes)")
    sub.add_parser("routes", help="Lista la compatibilidad fuente×tarea declarada")
    a = sub.add_parser("audit", help="Auditoría técnica de sitio (metadatos agregados, sin PHI)")
    a.add_argument("--dir", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--approval-ref", required=True, help="Referencia de aprobación institucional")
    a.add_argument("--salt", required=True, help="Sal local (≥16 caracteres) para seudonimizar")
    a.add_argument("--max-files", type=int, default=None)
    args = ap.parse_args(argv)
    if args.cmd == "demo":
        from .experiments import run_all
        path, _ = run_all(args.workdir, args.n_a, args.n_b, args.seed, args.n_boot)
        print(f"\nReporte: {path}")
    elif args.cmd == "truth-matrix":
        from .status import truth_matrix_markdown
        print(truth_matrix_markdown())
    elif args.cmd == "routes":
        from . import governance as G
        for (s, t), (st, why) in sorted(G.COMPAT.items()):
            print(f"{s:28s} {t:26s} {st:12s} {why}")
    elif args.cmd == "audit":
        from .audit import site_audit
        from .experiments import DEMO_SAP
        from .qc import qc_config_from_protocol
        rep = site_audit(args.dir, args.out, approval_ref=args.approval_ref, salt=args.salt,
                         qc_config=qc_config_from_protocol(**DEMO_SAP["qc"]), max_files=args.max_files)
        print(f"Auditoría: {rep['n_loaded']}/{rep['n_files']} archivos; informe en {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
