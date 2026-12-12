"""Opt-in real Nginx regression checks on cached VM images, without building images.

DATALENS_NGINX_VM_TEST=1 python3 -m unittest discover -s tests/deployment -p test_nginx_runtime.py -v
Only disposable, uniquely named HTTP fixtures are created; no database or operator stack is touched.
"""

import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

HARNESS = r'''
import json,subprocess,sys,tempfile,uuid,socket,time,urllib.request,urllib.error
from pathlib import Path
payload=json.load(sys.stdin)
prefix='datalens-nginx-test-'+uuid.uuid4().hex[:10]
network=prefix+'-net';containers=[];checks=[]
root=Path(tempfile.mkdtemp(prefix=prefix+'-',dir='/home/ubuntu'))
backend_image='dmjx/datalens@sha256:f81912dd4aa5c2252821909d7bf628dd0fda6dc90c628a48adf5dc8f5de9d609'
frontend_image=payload['image']
def docker(*args):
 r=subprocess.run(['sudo','-n','docker',*args],capture_output=True,text=True,timeout=45)
 if r.returncode:raise RuntimeError('Docker fixture operation failed: '+args[0])
 return r.stdout.strip()
def check(name,passed,detail=''):
 checks.append({'check':name,'passed':bool(passed),'detail':detail})
def request(path,method='GET',body=None):
 q=urllib.request.Request('http://127.0.0.1:'+str(port)+path,method=method,data=body,headers={'Host':'localhost:'+str(port),'Content-Type':'application/json','X-Forwarded-For':'untrusted-spoof','X-Forwarded-Proto':'https'})
 try:r=urllib.request.urlopen(q,timeout=3)
 except urllib.error.HTTPError as e:r=e
 raw=r.read()
 try:data=json.loads(raw)
 except (ValueError,UnicodeError):data=None
 return r.status,data,raw
def wait_http():
 for _ in range(50):
  try:
   if request('/health/')[0]==200:return True
  except (OSError,urllib.error.URLError):pass
  time.sleep(.2)
 return False
code=r"""
from http.server import BaseHTTPRequestHandler,HTTPServer
import json,os
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):self.reply()
 def do_POST(self):self.reply()
 def log_message(self,*args):pass
 def reply(self):
  body=self.rfile.read(int(self.headers.get('Content-Length',0))).decode()
  self.send_response(404 if self.path.startswith('/api/does-not-exist') else 200)
  self.send_header('Content-Type','application/json');self.end_headers()
  self.wfile.write(json.dumps({'status':'ok','marker':os.getenv('MARKER'),'path':self.path,'method':self.command,'host':self.headers.get('Host'),'proto':self.headers.get('X-Forwarded-Proto'),'xff':self.headers.get('X-Forwarded-For'),'edge':self.headers.get('X-Fixture-Edge'),'body':body}).encode())
HTTPServer(('0.0.0.0',8000),Handler).serve_forever()
"""
def backend(name,marker,ip=None,reserve=False):
 args=['run','-d','--pull','never','--name',name,'--network',network,'--label','io.kwdt.fixture='+prefix]
 if ip:args+=['--ip',ip]
 if not reserve:args+=['--network-alias','backend','-e','MARKER='+marker]
 args += [backend_image,'python','-c', 'import time;time.sleep(90)' if reserve else code]
 containers.append(name);docker(*args)
 if not reserve:
  for _ in range(50):
   r=subprocess.run(['sudo','-n','docker','exec',name,'python','-c',"import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health/',timeout=1)"],capture_output=True,timeout=5)
   if r.returncode==0:break
   time.sleep(.2)
  else:raise RuntimeError('HTTP backend fixture did not start')
 return docker('inspect','--format','{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}',name)
try:
 for image in [backend_image,frontend_image]:docker('image','inspect','--format','{{.Architecture}}',image)
 docker('network','create','--label','io.kwdt.fixture='+prefix,network)
 old=prefix+'-backend-one';old_ip=backend(old,'first')
 upstream='http://backend:8000'
 if payload.get('custom_dns'):
  upstream='http://backend-v6.test:8000'
  address=root/'dns-address';address.write_text(old_ip);address.chmod(0o644)
  dns_code=r"""
import socketserver,struct,ipaddress
from pathlib import Path
class DNS(socketserver.BaseRequestHandler):
 def handle(self):
  data,sock=self.request;q=12
  while data[q]:q+=1+data[q]
  end=q+5;kind=struct.unpack('!H',data[q+1:q+3])[0]
  answer=b''
  if kind==28:
   ip=ipaddress.IPv6Address('::ffff:'+Path('/dns-address').read_text().strip()).packed
   answer=b'\xc0\x0c'+struct.pack('!HHIH',28,1,1,16)+ip
  response=data[:2]+struct.pack('!HHHHH',0x8180,1,1 if answer else 0,0,0)+data[12:end]+answer
  sock.sendto(response,self.client_address)
socketserver.UDPServer(('0.0.0.0',53),DNS).serve_forever()
"""
  dns=prefix+'-dns';containers.append(dns)
  docker('run','-d','--pull','never','--name',dns,'--network',network,'--mount','type=bind,src='+str(address)+',dst=/dns-address,readonly',backend_image,'python','-c',dns_code)
  dns_ip=docker('inspect','--format','{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}',dns)
  resolv=root/'resolv.conf';resolv.write_text('nameserver '+dns_ip+'\n');resolv.chmod(0o644)
 with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
 cfg=root/'default.conf'
 config=payload['config']
 # These pinned test images predate baked metadata; inject fixture-only maps.
 if '$datalens_version' in config:
  config='map $host $datalens_version { default "vm-fixture"; }\nmap $host $datalens_environment { default test; }\n'+config
 config=config.replace('proxy_set_header X-Real-IP $remote_addr;', 'proxy_set_header X-Real-IP $remote_addr;\n    proxy_set_header X-Fixture-Edge $remote_addr;')
 cfg.write_text(config);cfg.chmod(0o644)
 front=prefix+'-frontend';containers.append(front)
 target='/etc/nginx/templates/default.conf.template' if payload['template'] else '/etc/nginx/conf.d/default.conf'
 front_args=['run','-d','--pull','never','--name',front,'--network',network,'--label','io.kwdt.fixture='+prefix,'-p','127.0.0.1:'+str(port)+':'+str(payload['port']),'-e','BACKEND_UPSTREAM='+upstream,'-e','NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1','--mount','type=bind,src='+str(cfg)+',dst='+target+',readonly']
 if payload.get('custom_dns'):front_args+=['--mount','type=bind,src='+str(resolv)+',dst=/etc/resolv.conf,readonly']
 docker(*front_args,frontend_image)
 check('frontend_startup',wait_http())
 status,_,index=request('/');check('root_html',status==200 and b'<html' in index)
 status,_,deep=request('/communities/123/groups');check('spa_deep_link',status==200 and deep==index)
 for path in ['/assets/missing-chunk.js','/missing-style.css','/missing-script.js','/missing-icon.png','/missing.webmanifest']:
  status,_,raw=request(path);check('missing_asset_'+path,status==404 and raw!=index,'status='+str(status))
 _,echo,_=request('/api/v1/probe?preserve=query','POST',b'{"test":true}')
 check('api_uri_query_body_preserved',echo and echo['path']=='/api/v1/probe?preserve=query' and echo['method']=='POST' and echo['body']=='{"test":true}')
 expected_host='localhost:'+str(port) if payload.get('direct_ingress') else upstream.removeprefix('http://')
 check('configured_host_and_scheme_preserved',echo and echo['host']==expected_host and echo['proto']=='http')
 if payload.get('direct_ingress'):
  check('forwarded_client_identity_not_spoofable',echo and echo.get('xff')==echo.get('edge') and echo.get('edge') and 'untrusted-spoof' not in str(echo.get('xff')))
 status,_,raw=request('/api/does-not-exist');check('missing_api_no_spa',status==404 and raw!=index)
 marker='synthetic-token-must-not-appear-in-access-log'
 request('/reset-password?token='+marker)
 request('/accept-invitation?token='+marker)
 # Give access log writes time to reach Docker logs.
 time.sleep(.2)
 logs=docker('logs',front);check('access_logs_omit_secret_query',marker not in logs)
 before=docker('inspect','--format','{{.State.StartedAt}}',front)
 docker('rm','-f',old);containers.remove(old)
 backend(prefix+'-reservation','',ip=old_ip,reserve=True)
 new_ip=backend(prefix+'-backend-two','second')
 if payload.get('custom_dns'):address.write_text(new_ip)
 check('backend_ip_actually_changed',new_ip!=old_ip)
 started=time.monotonic();recovered=False
 while time.monotonic()-started<15:
  try:
   status,echo,_=request('/health/')
   if status==200 and echo and echo.get('marker')=='second':recovered=True;break
  except (OSError,urllib.error.URLError):pass
  time.sleep(.25)
 check('backend_ip_recovers_without_nginx_reload',recovered,'seconds='+str(round(time.monotonic()-started,2)))
 check('frontend_not_recreated',docker('inspect','--format','{{.State.StartedAt}}',front)==before)
 check('non_root_runtime',docker('inspect','--format','{{.Config.User}}',front)=='65532') if not payload['template'] else None
finally:
 for name in reversed(containers):
  subprocess.run(['sudo','-n','docker','rm','-f',name],capture_output=True,timeout=20)
 subprocess.run(['sudo','-n','docker','network','rm',network],capture_output=True,timeout=20)
 for file in root.iterdir():file.unlink()
 root.rmdir()
print(json.dumps(checks))
'''


@unittest.skipUnless(
    os.environ.get("DATALENS_NGINX_VM_TEST") == "1", "opt-in VM runtime test"
)
class NginxRuntimeTests(unittest.TestCase):
    def run_config(
        self, path, image, port, template, direct_ingress=False, custom_dns=False
    ):
        self.assertTrue(path.is_file(), "Runtime configuration must be provided")
        result = subprocess.run(
            [
                "multipass",
                "exec",
                os.environ.get("DATALENS_TEST_VM", "datalens-prod-test"),
                "--",
                "python3",
                "-c",
                HARNESS,
            ],
            input=json.dumps(
                {
                    "config": path.read_text(),
                    "image": image,
                    "port": port,
                    "template": template,
                    "direct_ingress": direct_ingress,
                    "custom_dns": custom_dns,
                }
            ),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])
        checks = json.loads(result.stdout)
        evidence = ROOT / "notes/deploy/testing-notes"
        evidence.mkdir(parents=True, exist_ok=True)
        (
            evidence
            / ("nginx-" + path.stem + ("-aaaa" if custom_dns else "") + "-results.json")
        ).write_text(json.dumps(checks, indent=2) + "\n")
        for check in checks:
            with self.subTest(check=check["check"]):
                self.assertTrue(check["passed"], check["detail"])

    def test_existing_image_template_routing_and_dns(self):
        self.run_config(
            ROOT / "frontend/nginx/default.conf.template",
            "dmjx/datalens@sha256:12d4dbc4d3fd48ff31e2e5618c721998a19e7a4ab94dac50db53c89318deb466",
            80,
            True,
        )

    def test_onprem_runtime_routing_and_dns(self):
        self.run_config(
            ROOT / "frontend/nginx/onprem.conf",
            "registry.access.redhat.com/hi/nginx@sha256:6174f18fe74728fca3b281993e71d804338daa2116425eb210bc143e087ccddc",
            8080,
            False,
            direct_ingress=True,
        )

    def test_rehearsal_template_routing_and_dns(self):
        self.run_config(
            ROOT / "deploy/onprem-test/nginx.conf",
            "dmjx/datalens@sha256:12d4dbc4d3fd48ff31e2e5618c721998a19e7a4ab94dac50db53c89318deb466",
            80,
            True,
            direct_ingress=True,
        )

    def test_staging_template_system_resolver_aaaa_only(self):
        self.run_config(
            ROOT / "frontend/nginx/default.conf.template",
            "dmjx/datalens@sha256:12d4dbc4d3fd48ff31e2e5618c721998a19e7a4ab94dac50db53c89318deb466",
            80,
            True,
            custom_dns=True,
        )


if __name__ == "__main__":
    unittest.main()
