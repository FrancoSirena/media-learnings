import re
s=open("docker-compose.yml").read()
n=0
for svc in ("qbittorrent","slskd"):
    m=re.search(r"\n  %s:\n(?:    .*\n|      .*\n)+"%svc,s); b=m.group(0)
    assert "      - /mnt/media:/data\n" in b and "/mnt/fast" not in b
    s=s.replace(b,b.replace("      - /mnt/media:/data\n","      - /mnt/media:/data\n      - /mnt/fast/incomplete:/data/incomplete   # in-progress downloads on the SSD\n",1)); n+=1
open("docker-compose.yml","w").write(s); print("patched",n)
