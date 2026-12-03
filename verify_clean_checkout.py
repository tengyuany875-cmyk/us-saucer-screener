"""Run CI tests in a new source-only directory without price/output caches."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile


def main():
    root=Path(__file__).resolve().parent
    target_parent=root/'output/clean-checkout'; target_parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='source-',dir=target_parent) as tmp:
        target=Path(tmp)
        for pattern in ['*.py','*.json','*.js','*.css','requirements*.txt']:
            for path in root.glob(pattern): shutil.copyfile(path,target/path.name)
        for folder in ['pullback_v2','tests']:
            shutil.copytree(root/folder,target/folder,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        assert not (target/'cache').exists() and not (target/'output').exists()
        env={**os.environ,'PYTHONUTF8':'1','TEMP':str(target),'TMP':str(target)}
        for command in [[sys.executable,'-m','unittest','discover','-v'],[sys.executable,'synthetic_test.py'],
                        ['node','--test','tests/v2_reviews.test.cjs','tests/v2_freshness.test.cjs'],['node','--check','pullback_v2/ui.js'],
                        ['node','--check','weekly_chart.js']]:
            subprocess.run(command,cwd=target,env=env,check=True)
        print('SOURCE_ONLY_CI_CHECK_PASSED (no price caches or output fixtures copied)',flush=True)


if __name__=='__main__': main()
