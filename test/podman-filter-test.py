#!/usr/bin/env python3
""" Tests bin/podman-filter's rules, with requests like the ones nomad's podman driver sends """

import os
import sys
import tempfile
import types

from lib import HIND, pf

TMP = os.path.realpath(tempfile.mkdtemp())
ALLOC = 'f19f5c6a-d5dc-9203-0057-a05081035f2d'
OTHER = '11111111-d5dc-9203-0057-a05081035f2d'
ARGS = types.SimpleNamespace(alloc_dir=f'{TMP}/alloc', pv=f'{TMP}/pv')
TASK = f'{TMP}/alloc/{ALLOC}/http'
for d in (f'{TASK}/local', f'{TASK}/secrets', f'{TMP}/alloc/{ALLOC}/alloc/logs',
          f'{TMP}/alloc/{OTHER}/http/secrets', f'{TMP}/pv/www-app', f'{TMP}/pv/CERTS'):
  os.makedirs(d)
os.symlink('/', f'{TASK}/local/root')
os.symlink('/etc', f'{TMP}/pv/sneaky')

EXTRA = f'{TMP}/extra.toml'
with open(EXTRA, 'w', encoding='utf8') as f:
  f.write(f'''
capabilities = ["sys_nice"]
mounts = ["{TMP}/pv/*", "{TMP}/pv/www-ci-db/*", "/home", "/opt/.petabox/dbserver:ro"]
[[image]]
name = "registry.example.com/www/offline/*"
host_network = true
[[image]]
name = "registry.example.com/ia/petabox/*"
host_network = true
mounts = ["/var/petabox", "/opt/conf:ro"]
[[image]]
name = "registry.example.com/www/nohost/*"
mounts = ["/var/nohost"]
''')
POLICY = pf.Policy([f'{HIND}/etc/policy.toml', EXTRA])
DEFAULT = pf.Policy([f'{HIND}/etc/policy.toml'])

OFFLINE = ['registry.example.com/www/offline/main:abc']
CURL = ['docker.io/curlimages/curl:8.24.0']
HOST = {'nsmode': 'host'}
fails = tests = 0


def bind(src, dest='/x', *options):
  return {'type': 'bind', 'source': src, 'destination': dest, **({'options': list(options)} if options else {})}


def job(mounts=(), name='www-app', task='http', **settings):
  return {
    'name': f'http-{ALLOC}', 'image': 'sha256:abc', 'env': {'NOMAD_JOB_NAME': name, 'PORT': '80'},
    'labels': {'com.hashicorp.nomad.alloc_id': ALLOC, 'com.hashicorp.nomad.job_name': name,
               'com.hashicorp.nomad.task_name': task},
    'log_configuration': {'driver': 'k8s-file', 'path': f'{TMP}/alloc/{ALLOC}/alloc/logs/.http.stdout.fifo'},
    'pidns': {}, 'utsns': {}, 'ipcns': {}, 'userns': {}, 'cgroupns': {}, 'netns': {'nsmode': 'bridge'},
    'cgroup_parent': 'nomad.slice',
    'resource_limits': {'memory': {'limit': 314572800}, 'cpu': {'shares': 100}}, 'oom_score_adj': 0,
    'mounts': [bind(f'{TMP}/alloc/{ALLOC}/alloc', '/alloc'), bind(f'{TASK}/local', '/local'),
               bind(f'{TASK}/secrets', '/secrets'), *mounts],
    **settings,
  }


def expect(what, spec, *reasons, images=(), policy=POLICY, mkdirs=()):
  """ each of `reasons` has to be found in the refusal.  No reasons means it should be allowed """
  global fails, tests
  tests += 1
  bad, made = pf.check(spec, list(images), policy, ARGS)
  if len(bad) != len(reasons) or not all(any(r in b for b in bad) for r in reasons) or (
      not bad and made != list(mkdirs)):
    fails += 1
    print(f'FAIL: {what}\n  expected: {list(reasons)} {list(mkdirs)}\n  got:      {bad} {made}')


# ordinary jobs
expect('plain', job())
expect('plain, default policy', job(), policy=DEFAULT)
expect('command', job(command=['sh', '-c', 'x'], entrypoint=['x'], work_dir='/x', user='nobody'))
expect('ports', job(portmappings=[{'host_port': 20000, 'container_port': 80}], hostname='x', init=True))
expect('tmpfs', job([{'type': 'tmpfs', 'destination': '/x', 'options': ['size=1m']}]))
expect('own files', job([bind(f'{TASK}/local/x.xml')]))
expect('cap ok', job(cap_add=['CAP_IPC_LOCK', 'ipc_lock', 'sys_nice']))
expect('drop caps', job(cap_drop=['ALL'], no_new_privileges=True, read_only_filesystem=True))
expect('no network', job(netns={'nsmode': 'none'}))
expect('named network', job(Networks={'no-egress': {}}))
expect('same job network', job(netns={'nsmode': 'container', 'value': f'db-{ALLOC}'}))
expect('userns auto', job(userns={'nsmode': 'auto'}, idmappings={'AutoUserNs': True}))
expect('log tag', job(log_configuration={'driver': 'journald', 'options': {'tag': 'x'}}))

expect('cgroups v1', job(cgroup_parent=''))

# /pv
expect('pv', job([bind(f'{TMP}/pv/www-app', '/pv')]))
expect('pv trailing /', job([bind(f'{TMP}/pv/www-app/', '/pv')]))
expect('new pv', job([bind(f'{TMP}/pv/www-new')], name='www-new'), mkdirs=[f'{TMP}/pv/www-new'])
for name in ('www-ci', 'www-ci-main', 'www-ci/periodic-1767139200'):
  expect('new branch pv', job([bind(f'{TMP}/pv/www-ci-db/main')], name=name, task='db'), mkdirs=[f'{TMP}/pv/www-ci-db/main'])
expect("other project's branch pv", job([bind(f'{TMP}/pv/www-ci-db/main')]), "another project's or task's")
expect('branch', job([bind(f'{TMP}/pv/www-app')], name='www-app-fix-1'))
expect('branch db', job([bind(f'{TMP}/pv/www-app-db')], name='www-app-fix-1', task='db'), mkdirs=[f'{TMP}/pv/www-app-db'])
expect('db, but not the db task', job([bind(f'{TMP}/pv/www-app-db')]), "another project's or task's")
expect('main db', job([bind(f'{TMP}/pv/www-app-db')], task='db'), mkdirs=[f'{TMP}/pv/www-app-db'])
for name in ('www-av', 'www-application', 'www', 'ia-petabox', ''):
  expect(f'pv from "{name}"', job([bind(f'{TMP}/pv/www-app')], name=name), "another project's or task's")
expect('pv, faked env name', job([bind(f'{TMP}/pv/www-app')], name='www-av', env={'NOMAD_JOB_NAME': 'www-app'}), "another project's or task's")
for name in ('www-app', 'www-app-fix-1'):
  expect('task', job([bind(f'{TMP}/pv/www-app-redis')], name=name, task='redis'), mkdirs=[f'{TMP}/pv/www-app-redis'])
  expect('other task', job([bind(f'{TMP}/pv/www-app-redis')], name=name), "another project's or task's")
for db in ('www-app-fix-1-pg',):
  expect('db per branch', job([bind(f'{TMP}/pv/{db}')], name='www-app-fix-1', task='pg'), mkdirs=[f'{TMP}/pv/{db}'])
  expect("other branch's db", job([bind(f'{TMP}/pv/{db}')], name='www-app-fix-2', task='pg'), "another project's or task's")
expect('project named db', job([bind(f'{TMP}/pv/www-db')], task='db'), "another project's or task's")
expect('task named like a project', job([bind(f'{TMP}/pv/www-av')], task='av'), "another project's or task's")
expect('no job label', job([bind(f'{TMP}/pv/www-app')], labels={'com.hashicorp.nomad.alloc_id': ALLOC}), "another project's or task's")
expect('longer named project', job([bind(f'{TMP}/pv/www-app-two')]), "another project's or task's")
expect('all of pv', job([bind(f'{TMP}/pv')]), 'only its subdirs')
expect('all of pv/', job([bind(f'{TMP}/pv/')]), 'only its subdirs')
expect('all branches', job([bind(f'{TMP}/pv/www-ci-db')]), 'only its subdirs')
expect('nested', job([bind(f'{TMP}/pv/www-app/x')]), 'mount:')
expect('certs', job([bind(f'{TMP}/pv/CERTS')]), 'mount:')
expect('dots', job([bind(f'{TMP}/pv/..')]), 'mount:')
expect('dots 2', job([bind(f'{TMP}/pv/www-app/../CERTS')]), 'mount:')
expect('dot', job([bind(f'{TMP}/pv/.')]), 'mount:')
expect('double /', job([bind(f'{TMP}//pv/www-app')]), 'mount:')
expect('pv symlink', job([bind(f'{TMP}/pv/sneaky')], name='sneaky'), 'symlink')

# other mounts
for path in ('/', '/etc', '/root/.ssh', '/run/podman/podman.sock', '/run/hind', '/proc', '/homes', '/home/x',
             f'{TMP}/pv/.hind', f'{TMP}/pv/.hind/policy.toml', '/opt/nomad/data', '', 'etc', '/opt/.petabox', f'{TMP}/alloc', f'{TMP}/alloc/{ALLOC}'):
  expect(f'mount {path}', job([bind(path)]), 'mount:')
expect('home', job([bind('/home', '/home', 'rw')]))
expect('home, default policy', job([bind('/home', '/home')]), 'mount: /home', policy=DEFAULT)
expect('ro', job([bind('/opt/.petabox/dbserver', '/x', 'ro')]))
expect('ro as rw', job([bind('/opt/.petabox/dbserver', '/x')]), 'read-write')
expect('ro and rw', job([bind('/opt/.petabox/dbserver', '/x', 'ro', 'rw')]), 'mount:')
expect('shared', job([bind('/home', '/home', 'rshared')]), 'mount options')
expect('chown', job([bind('/home', '/home', 'U')]), 'mount options')
expect('other alloc', job([bind(f'{TMP}/alloc/{OTHER}/http/secrets')]), 'mount:')
expect('alloc symlink', job([bind(f'{TASK}/local/root/etc')]), 'leaves its allocation')
expect('volume type', job([{'type': 'volume', 'source': 'x', 'destination': '/x'}]), 'mount type')
expect('no labels', {**job(), 'labels': {}}, *['mount:'] * 3, 'log path')
expect('2 problems', job([bind('/etc'), bind('/root')], privileged=True), '/etc', '/root', 'privileged')

# taking over the VM
expect('privileged', job(privileged=True), 'privileged')
expect('caps', job(cap_add=['SYS_ADMIN', 'ipc_lock']), 'cap_add: SYS_ADMIN')
expect('cap all', job(cap_add=['all']), 'cap_add: ALL')
expect('cap ok, default policy', job(cap_add=['ipc_lock']), policy=DEFAULT)
expect('cap, default policy', job(cap_add=['sys_nice']), 'cap_add: SYS_NICE', policy=DEFAULT)
for key, val in {
  'devices': [{'path': '/dev/sda'}], 'sysctl': {'kernel.x': '1'}, 'apparmor_profile': 'unconfined',
  'seccomp_profile_path': 'unconfined', 'selinux_opts': ['disable'], 'unmask': ['ALL'], 'mask': ['/x'],
  'procfs_opts': ['x'], 'annotations': {'run.oci.x': '1'}, 'init_path': '/etc/shadow', 'rootfs': '/',
  'volumes': [{'Name': 'x'}], 'overlay_volumes': [{'source': '/etc'}], 'volumes_from': ['x'],
  'image_volume_mode': 'bind', 'conmon_pid_file': '/etc/x', 'oci_runtime': '/x', 'pod': 'x', 'secrets': ['x'],
  'cgroup_parent': '/x', 'cgroups_mode': 'disabled', 'systemd': 'always', 'rootfs_propagation': 'shared',
  'labels_nested': True, 'a_new_setting': 'x',
}.items():
  expect(key, job(**{key: val}), key)
expect('idmappings', job(idmappings={'UIDMap': [{'host_id': 0}]}), 'idmappings')
expect('device limits', job(resource_limits={'devices': [{'allow': True}]}), 'resource_limits.devices')
expect('log path', job(log_configuration={'path': '/etc/cron.d/x'}), 'log path')
expect('log option', job(log_configuration={'options': {'path': '/etc/cron.d/x'}}), 'log options')
for key in ('pidns', 'ipcns', 'utsns', 'cgroupns', 'userns'):
  expect(f'{key} host', job(**{key: HOST}), f'{key}: host')
for key in ('pidns', 'ipcns', 'netns', 'userns'):
  expect(f'{key} path', job(**{key: {'nsmode': 'path', 'value': '/proc/1/ns/net'}}), f'{key}: path')
  expect(f'{key} other', job(**{key: {'nsmode': 'container', 'value': f'http-{OTHER}'}}), f'{key}: container')

# host network
expect('host', job(netns=HOST), 'network_mode', images=['docker.io/library/alpine:latest'])
expect('host, unknown image', job(netns=HOST), 'network_mode')
expect('host offline', job([bind(f'{TMP}/pv/www-app', '/pv')], netns=HOST), images=OFFLINE)
expect('host same path', job([bind('/home', '/home')], netns=HOST), images=OFFLINE)
expect('host offline, default policy', job(netns=HOST), 'network_mode', images=OFFLINE, policy=DEFAULT)
expect('host lookalike', job(netns=HOST), 'network_mode', images=['registry.example.com/www/offline-evil/main:x'])
expect('host lookalike 2', job(netns=HOST), 'network_mode', images=['evil.com/registry.example.com/www/offline/x:x'])
expect('host w/ command', job(netns=HOST, command=['sh']), 'network_mode', 'command', images=OFFLINE)
expect('host w/ entrypoint', job(netns=HOST, entrypoint=['sh']), 'network_mode', 'entrypoint', images=OFFLINE)
expect('host w/ env', job(netns=HOST, env={'LD_PRELOAD': '/local/x.so'}), 'network_mode', 'LD_PRELOAD', images=OFFLINE)
expect('host w/ mount over code', job([bind(f'{TMP}/pv/www-app', '/usr/bin')], netns=HOST), 'network_mode', '/usr/bin', images=OFFLINE)
expect('host fake name', job(netns=HOST, name='www-offline'), 'network_mode', images=['evil.com/x:x'])


# mounts for just 1 image
PETABOX = ['registry.example.com/ia/petabox/some-branch:abc']
VAR = bind('/var/petabox', '/var/petabox')
expect('petabox', job([VAR, bind('/opt/conf', '/opt/conf', 'ro')], netns=HOST), images=PETABOX)
expect('petabox, no host', job([VAR]), images=PETABOX)
expect('petabox conf rw', job([bind('/opt/conf', '/opt/conf')], netns=HOST), 'read-write', images=PETABOX)
expect('petabox mount, other image', job([VAR]), 'mount: /var/petabox', images=OFFLINE)
expect('petabox mount, unknown image', job([VAR]), 'mount: /var/petabox')
expect('petabox mount, fake name', job([VAR], name='ia-petabox'), 'mount: /var/petabox', images=['evil.com/x:x'])
expect('petabox mount, elsewhere', job([bind('/var/petabox', '/x')]), 'mount: /var/petabox', 'onto: /x', images=PETABOX)
expect('petabox mount w/ args', job([VAR], command=['sh']), 'mount: /var/petabox', 'command', images=PETABOX)
expect('petabox, plain w/ args', job(command=['sh']), images=PETABOX)
expect('nohost', job([bind('/var/nohost', '/var/nohost')]), images=['registry.example.com/www/nohost/main:x'])
expect('nohost w/ host', job(netns=HOST), 'network_mode', images=['registry.example.com/www/nohost/main:x'])


def kv(script='echo hi "http://localhost:8500/v1/kv/www-app"', **settings):
  return job(netns=HOST, command=['sh', '-euc', script], **{'env': {'KV_SECRETS': 'x', 'NOMAD_X': 'x', 'no_proxy': 'x'}, **settings})
KV = pf.Policy([f'{HIND}/etc/policy.toml'])
KV.images = [{**KV.images[0], 'script_sha256': pf.script_sha256(kv())}]
expect('kv', kv(), images=CURL, policy=KV)
expect('kv cron', kv(name='www-app/periodic-1767139200'), images=CURL, policy=KV)
expect('kv other job', kv(name='www-evil'), 'network_mode', 'script_sha256', images=CURL, policy=KV)
expect('kv changed', kv('rm -rf /'), 'network_mode', 'script_sha256', images=CURL, policy=KV)
expect('kv env', kv(env={'CURL_HOME': '/local'}), 'network_mode', 'CURL_HOME', images=CURL, policy=KV)
expect('kv other image', kv(), 'network_mode', images=['docker.io/curlimages/curl:9'], policy=KV)
expect('kv extra arg', {**kv(), 'command': ['sh', '-euc', 'x', 'y']}, 'network_mode', 'script_sha256', images=CURL, policy=KV)

# bad policies
for text in ('mounts = "/x"', 'mounts = ["x"]', 'mounts = ["/"]', 'mounts = ["/*"]', 'mounts = ["/a/*/b"]', 'mounts = [1]',
             'mounts = ["/a/../b"]', 'mounts = ["/a:rx"]', 'typo = 1', 'enforce = "no"', 'capabilities = [1]',
             '[[image]]\nname = "*"', '[[image]]\nname = "a.com/*/x"', '[[image]]\nx = "a/b"', '[[image]]\nhost_network = true',
             '[[image]]\nname = "a/b"\nhost_network = "yes"', '[[image]]\nname = "a/b"\nmounts = ["/"]', '[[image]]\nname = "a/b"\nmounts = "/x"',
             'image = ["a/b"]', 'image = "a/b"', 'not toml'):
  tests += 1
  with open(f'{TMP}/bad.toml', 'w', encoding='utf8') as f: f.write(text)
  try:
    pf.Policy([f'{TMP}/bad.toml'])
    fails += 1
    print('FAIL: accepted bad policy:', text)
  except ValueError:
    pass

# only root can be able to write to the extra policy, and its dir
os.mkdir(f'{TMP}/pv/.hind')
os.symlink(f'{TMP}/pv/.hind', f'{TMP}/pv/link')
with open(f'{TMP}/pv/.hind/policy.toml', 'w', encoding='utf8') as f: f.write('mounts = ["/x"]')
for dirname, dir_mode, file_mode, ok in (('.hind', 0o755, 0o644, True), ('.hind', 0o777, 0o644, False),
                                         ('.hind', 0o755, 0o666, False), ('link', 0o755, 0o644, False)):
  tests += 1
  os.chmod(f'{TMP}/pv/.hind', dir_mode)
  os.chmod(f'{TMP}/pv/.hind/policy.toml', file_mode)
  try:
    accepted = len(pf.Policy([f'{HIND}/etc/policy.toml', f'{TMP}/pv/{dirname}/policy.toml']).files) == 2
  except ValueError:
    accepted = False
  if accepted != ok:
    fails += 1
    print('FAIL: policy file permissions:', dirname, oct(dir_mode), oct(file_mode))
tests += 1
try:
  pf.only_admin_can_write('/x', types.SimpleNamespace(st_uid=os.geteuid() + 1, st_mode=0o100644))
  fails += 1
  print('FAIL: accepted policy file from another user')
except ValueError:
  pass

print(f'{tests - fails} of {tests} tests passed')
sys.exit(1 if fails else 0)
