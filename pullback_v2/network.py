"""Keep TLS verification enabled with an ASCII CA path on Windows/curl."""
from contextlib import contextmanager
from pathlib import Path
import shutil
import tempfile
import certifi
from curl_cffi.requests import Session
import yfinance as yf


@contextmanager
def verified_session():
    # libcurl on Windows cannot reliably open a CA file under a Unicode venv
    # path. Copy the *same* Mozilla CA bundle, not a weaker verification policy.
    with tempfile.TemporaryDirectory(prefix='daily-v2-ca-') as temp:
        bundle=Path(temp)/'cacert.pem'; shutil.copyfile(certifi.where(),bundle)
        session=Session(impersonate='chrome',verify=str(bundle))
        try: yield session
        finally: session.close()


def downloader(session):
    def download(**kwargs): return yf.download(session=session,**kwargs)
    return download
