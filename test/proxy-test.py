#!/usr/bin/env python3
""" Tests bin/podman-filter running for real, between a pretend nomad and a pretend podman """

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

from lib import HIND, done, ok

os.umask(0o022)
TMP = os.path.realpath(tempfile.mkdtemp())
PV = f'{TMP}/pv'
EXTRA = f'{PV}/.hind/policy.toml'
LOG = f'{TMP}/log'
os.mkdir(PV)
# the default policy, but for our temporary /pv
with open(f'{HIND}/etc/policy.toml', encoding='utf8') as f: default_policy = f.read()
with open(f'{TMP}/policy.toml', 'w', encoding='utf8') as f: f.write(default_policy.replace('"/pv/*"', f'"{PV}/*"'))

seen = [] # requests that got through to podman


################################################################################################
# pretend podman: answers 1 request per connection

def podman(conn):
  data = b''
  while b'\r\n\r\n' not in data:
    more = conn.recv(65536)
    if not more: return conn.close()
    data += more
  head, _, body = data.partition(b'\r\n\r\n')
  size = next((int(h.split(b':')[1]) for h in head.split(b'\r\n') if h.lower().startswith(b'content-length:')), 0)
  while len(body) < size: body += conn.recv(65536)
  line = head.split(b'\r\n')[0].decode()
  seen.append({'line': line, 'head': head.decode(), 'body': body})

  if line.startswith('POST') and line.split()[1].endswith('/start') and '/exec/' in line:
    # `nomad alloc exec`: becomes a two-way stream
    conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/vnd.docker.raw-stream\r\n\r\n')
    while chunk := conn.recv(65536): conn.sendall(b'echo:' + chunk)
    return conn.close()

  answer = {}
  if '/images/sha256:offline/json' in line: answer = {'RepoTags': ['registry.example.com/www/offline/main:1']}
  answer = json.dumps(answer).encode()
  conn.sendall(b'HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n%s' % (len(answer), answer))
  return conn.close()


def listen():
  server = socket.socket(socket.AF_UNIX)
  server.bind(f'{TMP}/podman.sock')
  server.listen(50)
  while True: threading.Thread(target=podman, args=(server.accept()[0],), daemon=True).start()


################################################################################################
# pretend nomad

def connect():
  conn = socket.socket(socket.AF_UNIX)
  conn.settimeout(20)
  conn.connect(f'{TMP}/filter.sock')
  return conn


def raw(data):
  """ returns (status, answer, [requests podman got]) """
  before = len(seen)
  conn = connect()
  conn.sendall(data)
  answer = b''
  while more := conn.recv(65536): answer += more
  conn.close()
  status = int(answer.split()[1]) if answer else 0
  return status, answer.decode(), [s for s in seen[before:] if '/images/sha256:' not in s['line']]


def request(line, body=None, headers=''):
  body = b'' if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
  return raw(f'{line} HTTP/1.1\r\nHost: d\r\nContent-Length: {len(body)}\r\n{headers}\r\n'.encode() + body)


def create(job='www-app', **settings):
  return request('POST /v1.0.0/libpod/containers/create', {
    'name': 'x', 'labels': {'com.hashicorp.nomad.job_name': job, 'com.hashicorp.nomad.task_name': 'http'}, **settings})


def bind(src):
  return {'mounts': [{'type': 'bind', 'source': src, 'destination': '/x'}]}


def logged(text):
  with open(LOG, encoding='utf8') as f: return text in f.read()


def write_policy(text):
  with open(EXTRA, 'w', encoding='utf8') as f: f.write(text)


def allowed(what, result):
  status, answer, got = result
  ok(what, status == 200 and len(got) == 1, (status, answer, got))


def refused(what, result, why=''):
  status, answer, got = result
  ok(what, status == 403 and not got and 'refused by hind policy' in answer and why in answer, (status, answer, got))


def start_filter():
  if os.path.exists(LOG): os.unlink(LOG)
  with open(LOG, 'w', encoding='utf8') as log_file: return subprocess.Popen([
    sys.executable, '-I', f'{HIND}/bin/podman-filter', '--listen', f'{TMP}/filter.sock', '--podman', f'{TMP}/podman.sock',
    '--policy', f'{TMP}/policy.toml', EXTRA, '--pv', PV, '--alloc-dir', f'{TMP}/alloc',
  ], stdout=log_file, stderr=log_file)


def wait_for_start():
  for _ in range(100):
    if logged('listening on'): break
    time.sleep(.1)


threading.Thread(target=listen, daemon=True).start()
proc = start_filter()
try:
  wait_for_start()
  ok('only root can use the socket', os.stat(f'{TMP}/filter.sock').st_mode & 0o077 == 0)

  # Everything the driver does, besides `create`, `exec` and `images/load` (which we don't allow).  From:
  #   https://github.com/hashicorp/nomad-driver-podman/tree/v0.6.6/api
  for line in ('GET /libpod/_ping', 'GET /v1.0.0/libpod/info',
               'GET /v1.0.0/libpod/containers/http-f19f5c6a/json',
               'GET /v1.0.0/libpod/containers/abc/logs?follow=true&since=1&stdout=true&stderr=true',
               'GET /v1.0.0/libpod/containers/abc/stats?stream=false',
               'POST /v1.0.0/libpod/containers/abc/kill?signal=SIGTERM',
               'POST /v1.0.0/libpod/containers/abc/start',
               'POST /v1.0.0/libpod/containers/abc/stop?timeout=5&ignore=true',
               'POST /v1.0.0/libpod/containers/abc/wait?condition=running&condition=exited',
               'DELETE /v1.0.0/libpod/containers/abc?force=true&volumes=true',
               'GET /v1.0.0/libpod/exec/abc/json', 'POST /v1.0.0/libpod/exec/abc/resize?h=24&w=80',
               'GET /v1.0.0/libpod/images/ghcr.io/internetarchive/hello-js:main/json',
               'POST /v1.0.0/libpod/images/pull?reference=docker.io%2Fcaddy&tlsVerify=true',
               'GET /v4.0.0/libpod/networks/podman/exists'):
    allowed(f'driver: {line}', request(line))
  allowed('exec', request('POST /v1.0.0/libpod/containers/abc/exec', {'Cmd': ['sh'], 'Privileged': False}))

  # other ways to make containers, change images, etc.
  for line in ('POST /v1.0.0/libpod/images/load', 'POST /v1.0.0/libpod/build', 'POST /v1.0.0/libpod/pods/create',
               'POST /v1.0.0/libpod/play/kube', 'POST /v1.0.0/libpod/images/abc/tag?repo=x', 'POST /v1.0.0/libpod/volumes/create',
               'POST /v1.41/containers/create', 'POST /containers/create', 'POST /containers/abc/exec', 'GET /exec/abc/json',
               'POST /v1.0.0/libpod/commit?container=abc',
               'PUT /v1.0.0/libpod/containers/abc/archive?path=/', 'POST /v1.0.0/libpod/containers/x/../create',
               'GET /v1.0.0/libpod/images/../secrets/x/json', 'POST /v1.0.0/libpod/containers/%63reate', 'POST /v1.0.0//libpod/containers/create', 'GET /'):
    refused(f'not allowed: {line}', request(line, {}))

  # containers
  spec = {'labels': {'com.hashicorp.nomad.job_name': 'www-app'}, 'image': 'sha256:abc', 'env': {'A': 'ü "x"'}}
  result = request('POST /v1.0.0/libpod/containers/create', spec)
  allowed('create', result)
  ok('create is passed along as is', json.loads(result[2][0]['body']) == spec)
  refused('privileged', create(privileged=True), 'privileged')
  refused('mount /etc', create(**bind('/etc')), 'mount: /etc')
  ok('logs refusals', logged('PODMAN-FILTER REFUSED job "www-app" container "x": mount: /etc'))
  create(job='www-app"\nPODMAN-FILTER fake line', privileged=True)
  ok('jobs can not add lines to the log', not logged('\nPODMAN-FILTER fake line'))
  refused('privileged exec', request('POST /v1.0.0/libpod/containers/abc/exec', {'Privileged': True}), 'privileged exec')

  allowed('pv', create(**bind(f'{PV}/www-app')))
  ok('makes pv dir', os.path.isdir(f'{PV}/www-app') and os.stat(f'{PV}/www-app').st_mode & 0o777 == 0o777)
  refused("other project's pv", create(job='www-other', **bind(f'{PV}/www-app2')))
  ok('makes no dir when refusing', not os.path.exists(f'{PV}/www-app2'))

  # odd requests
  CREATE = b'POST /v1.0.0/libpod/containers/create HTTP/1.1\r\nHost: d\r\n'
  refused('bad json', request('POST /v1.0.0/libpod/containers/create', b'{'))
  refused('chunked', raw(CREATE + b'Transfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n'), 'request size')
  refused('no size', raw(CREATE + b'\r\n{}'), 'request size')
  refused('size and chunked', raw(CREATE + b'Content-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n{}'), 'request size')
  refused('huge', raw(CREATE + b'Content-Length: 99999999999\r\n\r\n'), 'request size')
  # A 2nd request on the same connection wouldn't get checked.  So podman has to be told to only do the 1st one.
  _, _, got = raw(b'GET /v1.0.0/libpod/_ping HTTP/1.1\r\nHost: d\r\nConnection: keep-alive\r\n\r\n' +
                  CREATE + b'Content-Length: 19\r\n\r\n{"privileged":true}')
  headers = [h.lower() for h in got[0]['head'].split('\r\n') if h.lower().startswith('connection:')] if got else []
  ok('1 request per connection', headers == ['connection: close'], headers)

  # `nomad alloc exec`
  conn = connect()
  conn.sendall(b'POST /exec/abc/start HTTP/1.1\r\nHost: u\r\nContent-Type: application/json\r\n' +
               b'Content-Length: 16\r\n\r\n{"Detach":false}')
  reply = conn.recv(65536)
  ok('exec starts', b'200 OK' in reply, reply)
  for text in (b'ls\n', b'exit\n'):
    conn.sendall(text)
    reply = conn.recv(65536)
    ok('exec streams both ways', reply == b'echo:' + text, reply)
  conn.close()

  # changing the policy while running
  games = bind('/opt/games')
  refused('not in policy', create(**games))
  os.mkdir(os.path.dirname(EXTRA))
  write_policy('mounts = ["/opt/games"]\n[[image]]\nname = "registry.example.com/www/offline/*"\nhost_network = true\n')
  allowed('added to policy', create(**games))
  host = {'netns': {'nsmode': 'host'}}
  allowed('host network, for its image', create(image='sha256:offline', **host))
  refused('host network, for another image', create(image='sha256:other', **host), 'network_mode')
  write_policy('mounts = [')
  allowed('typo keeps using prior policy', create(**games))
  ok('logs typo', logged('BAD POLICY, using prior version'))
  write_policy('mounts = ["/opt/games", "/etc"]')
  os.chmod(EXTRA, 0o666)
  refused('policy that anyone can change is not used', create(**bind('/etc')))
  os.chmod(EXTRA, 0o644)
  write_policy('enforce = false')
  allowed('enforce = false', create(privileged=True))
  ok('logs what it would refuse', logged('WOULD REFUSE job "www-app"'))
  write_policy('mounts = ["/opt/games"]')
  allowed('policy fixed', create(**games))

  # reading a fifo blocks, like when NFS is stuck
  os.unlink(EXTRA)
  os.mkfifo(EXTRA, 0o644)
  results = []
  stuck = threading.Thread(target=lambda: results.append(create(**games)))
  stuck.start()
  time.sleep(.5)
  start = time.time()
  status, _, _ = request('GET /v1.0.0/libpod/_ping')
  ok('others keep working when /pv is stuck', status == 200 and time.time() - start < 2, status)
  stuck.join()
  ok('stuck /pv keeps using prior policy', results[0][0] == 200, results)
  os.close(os.open(EXTRA, os.O_RDWR)) # unstick
  os.unlink(EXTRA)
  refused('removed from policy', create(**games))

  ok('still running', proc.poll() is None)
  ok('no crashes', not logged('Traceback'))

  # starting with a bad policy
  write_policy('mounts = [')
  proc.kill()
  proc.wait()
  proc = start_filter()
  wait_for_start()
  ok('logs bad policy at start', logged('BAD POLICY, using just the default'))
  allowed('bad policy at start: default works', create(**bind(f'{PV}/www-app')))
  refused('bad policy at start: nothing extra', create(**games))
  write_policy('# just comments\n')
  allowed('only comments', create(**bind(f'{PV}/www-app')))
  refused('only comments: nothing extra', create(**games))
  write_policy('mounts = ["/opt/games"]')
  allowed('policy fixed after start', create(**games))
finally:
  proc.kill()

done()
