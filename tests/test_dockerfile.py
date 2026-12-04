"""The image loads the RTL-SDR Blog driver ahead of Debian's stock librtlsdr on every architecture (arm64 reads its
multiarch folders before /usr/local/lib), and the build checks that rtl_tcp and rtl_433 really use it."""
import os, re
s = open(os.path.join(os.path.dirname(__file__), "..", "Dockerfile")).read()
checks = [
    ("Blog folder listed before the multiarch ones", "echo /usr/local/lib > /etc/ld.so.conf.d/00-rtlsdr-blog.conf" in s),
    ("ldconfig runs after it", s.index("00-rtlsdr-blog.conf") < s.index("ldconfig", s.index("00-rtlsdr-blog.conf"))),
    ("build fails if a program picks the stock driver", "librtlsdr.so.0 => /usr/local/lib/" in s and "exit 1" in s),
    ("rtl_tcp and rtl_433 both checked", "command -v rtl_tcp" in s and "command -v rtl_433" in s),
    ("LD_LIBRARY_PATH set for the running app", re.search(r"^ENV .*LD_LIBRARY_PATH=/usr/local/lib", s, re.M) is not None),
]
ok = True
for name, c in checks:
    print("ok  " if c else "FAIL", name); ok = ok and c
print("ALL PASS" if ok else "FAIL")
raise SystemExit(0 if ok else 1)
