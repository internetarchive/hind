#!/usr/bin/env python3
""" Tests bin/audit.sh with a pretend nomad, and that it agrees with bin/podman-filter about /pv """

import http.server
import json
import os
import subprocess
import threading
import types
import urllib.parse

from lib import HIND, done, ok, pf

# (job, task, VM path, expected verdict)
CASES = [
  ('www-app', 'http', '/pv/www-app', 'ok'),
  ('www-app', 'http', '/pv/www-app/', 'ok'),
  ('www-app', 'db', '/pv/www-app-db', 'ok'),
  ('www-app', 'http', '/pv/www-app-db', 'OTHER'),
  ('www-app', 'http', '/pv/www-app-two', 'OTHER'),
  ('www-app', 'http', '/pv/www-av', 'OTHER'),
  ('www-app', 'av', '/pv/www-av', 'OTHER'),
  ('www-app', 'db', '/pv/www-db', 'OTHER'),
  ('www-app', 'http', '/pv', 'WHOLE'),
  ('www-app', 'http', '/pv/', 'WHOLE'),
  ('www-app', 'http', '/pv/www-app/sub', 'NESTED'),
  ('www-app', 'http', '/pv/CERTS', 'CHECK'),
  ('www-app', 'http', '/pv/.hind', 'CHECK'),
  ('www-app', 'http', '/pv/../etc', 'CHECK'),
  ('www-app', 'http', '/etc', 'CHECK'),
  ('www-app', 'http', '/pvx/www-app', 'CHECK'),
  ('www-app-fix-1', 'http', '/pv/www-app', 'ok'),
  ('www-app-fix-1', 'http', '/pv/www-app-fix-1', 'ok'),
  ('www-app-fix-1', 'db', '/pv/www-app-db', 'ok'),
  ('www-app-fix-1', 'db', '/pv/www-app-fix-1-db', 'ok'),
  ('www-app-fix-1', 'db', '/pv/www-app-fix-2-db', 'OTHER'),
  ('www-app-fix-1', 'http', '/home', 'CHECK'),
  ('www-app-fix-1', 'http', '/etc', 'CHECK'),
  ('www-application', 'http', '/pv/www-app', 'OTHER'),
]

DEFAULT = pf.Policy([f'{HIND}/etc/policy.toml'])
ARGS = types.SimpleNamespace(alloc_dir='/opt/nomad/data/alloc', pv='/pv')

jobs = {}
for name, task, path, _ in CASES:
  jobs.setdefault(name, {}).setdefault(task, {'volumes': []})['volumes'].append(f'{path}:/x')
jobs['ia-bad'] = {'http': {
  'privileged': True, 'network_mode': 'host', 'cap_add': ['sys_admin'], 'devices': [{'host_path': '/dev/sda'}],
}}


class Nomad(http.server.BaseHTTPRequestHandler):
  def do_GET(self): # pylint: disable=invalid-name
    path = urllib.parse.urlparse(self.path).path
    if self.headers.get('X-Nomad-Token') != 'test-token': return self.send_error(403)
    def job(name):
      return {'ID': name, 'Status': 'running', 'Namespace': 'default', 'TaskGroups': [{
        'Tasks': [{'Name': t, 'Driver': 'podman', 'Config': c} for t, c in jobs[name].items()]}]}
    body = json.dumps([*map(job, jobs)] if path == '/v1/jobs' else job(path.split('/')[-1])).encode()
    self.send_response(200)
    self.send_header('Content-Length', str(len(body)))
    self.end_headers()
    return self.wfile.write(body)

  def log_message(self, *_): # pylint: disable=arguments-differ
    pass


server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Nomad)
threading.Thread(target=server.serve_forever, daemon=True).start()


def audit(**env):
  """ returns {(job, task, value): verdict} """
  run = subprocess.run(['bash', f'{HIND}/bin/audit.sh'], capture_output=True, text=True, check=False, env={
    'PATH': os.environ['PATH'], 'NOMAD_ADDR': f'http://127.0.0.1:{server.server_port}', 'NOMAD_TOKEN': 'test-token', **env})
  ok('audit.sh runs', run.returncode == 0, run.stderr)
  # columns: VERDICT STATUS NAMESPACE JOB TASK WHAT VALUE
  rows = [line.split() for line in run.stdout.splitlines()[2:]]
  return {(r[3], r[4], r[-1]): r[0] for r in rows}


everything = audit(SHOW_ALL='1')
for name, task, path, want in CASES:
  got = everything.get((name, task, f'{path}:/x'))
  ok(f'audit: {name} {task} {path} is {want}', got == want, got)
  # the driver makes paths absolute & clean before asking podman
  labels = {pf.LABEL + 'job_name': name, pf.LABEL + 'task_name': task}
  why, _ = pf.check_mount({'type': 'bind', 'source': path}, {'labels': labels}, DEFAULT.mounts, ARGS)
  ok(f'filter agrees: {name} {task} {path} is {want}', (not why) == (want == 'ok'), why)

for value in ('true', 'host', 'sys_admin', '/dev/sda'):
  ok(f'audit: {value}', everything.get(('ia-bad', 'http', value)) == 'CHECK')

shown = audit()
ok('hides ok lines', 'ok' not in shown.values(), shown)
ok('shows main app', ('www-app', 'http', '/etc:/x') in shown)
ok('hides review app line that main app has', ('www-app-fix-1', 'http', '/etc:/x') not in shown)
ok('shows review app line that main app lacks', ('www-app-fix-1', 'http', '/home:/x') in shown)

done()
