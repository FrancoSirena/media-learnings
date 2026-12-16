import re,json,urllib.request,time,subprocess,sys
t=re.search(r"([0-9a-f]{32})",open("/home/franco_sirena/streamnico/ops/playback_guard.py").read()).group(1)
H={"Authorization":"MediaBrowser Token=\"%s\""%t}
end=time.time()+3*3600; prev=int(open("/sys/class/net/enp3s0/statistics/tx_bytes").read())
while time.time()<end:
  time.sleep(10)
  cur=int(open("/sys/class/net/enp3s0/statistics/tx_bytes").read()); mb=(cur-prev)*8/10/1e6; prev=cur
  p=subprocess.run(["ping","-c","3","-i","0.3","-W","2","192.168.68.59"],capture_output=True,text=True).stdout
  rt=re.findall(r"time=([\d.]+)",p)
  try: ss=json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8096/Sessions",headers=H),timeout=10))
  except Exception as e: ss=[]; print("sessions err",e)
  st=[(s.get("Client"),s["NowPlayingItem"]["Name"],round(s["PlayState"].get("PositionTicks",0)/1e7),s["PlayState"].get("IsPaused")) for s in ss if s.get("NowPlayingItem")]
  print(time.strftime("%T"),"tx%.0fMbit"%mb,"ping",rt,st,flush=True)
