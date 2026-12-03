#!/usr/bin/env python3
"""Run the exact installed-provider differential using an attributed Bun launcher."""
import argparse
from contextlib import contextmanager
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract',type=Path,required=True)
    parser.add_argument('--launcher',type=Path,required=True)
    args,remaining=parser.parse_known_args()
    spec=importlib.util.spec_from_file_location('provider_differential',args.contract.resolve())
    fixture=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=fixture
    spec.loader.exec_module(fixture)
    original=fixture.launch_installed
    @contextmanager
    def launch(options,*positional,**keywords):
        adapted=SimpleNamespace(**vars(options))
        adapted.bun=args.launcher.resolve()
        with original(adapted,*positional,**keywords) as session:
            yield session
    fixture.launch_installed=launch
    sys.argv=[str(args.contract),*remaining]
    fixture.main()


if __name__=='__main__':
    main()
