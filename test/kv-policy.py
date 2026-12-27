#!/usr/bin/env python3
"""
Does etc/policy.toml allow the `kv` task in the nomad repo's project.nomad?
If not, clusters will refuse every deploy that has secrets.

Usage: test/kv-policy.py [path to project.nomad]
(CI runs this for changes to either repo)
"""

import re
import sys

from lib import HIND, done, ok, pf

JOB = 'www-app'

with open(sys.argv[1], encoding='utf8') as f: src = f.read()
task = re.search(r'labels = \[ *"kv" *\](.*?)\n    } # end task "kv"', src, re.S)
if not task: sys.exit('FAIL: unable to find the `kv` task')
image = re.search(r'^\s*image\s*=\s*"([^"]+)"', task[1], re.M)
script = re.search(r'^\s*args\s*=\s*\["-euc", <<EOF\n(.*?\n)EOF$', task[1], re.S | re.M)
if not image or not script: sys.exit('FAIL: unable to find the `kv` task\'s image or script')

script = script[1].replace('${var.SLUG}', JOB)
if re.search(r'[$%]{', script): sys.exit('FAIL: the script has a new nomad variable, so this test needs an update')

spec = {
  'labels': {pf.LABEL + 'job_name': JOB, pf.LABEL + 'task_name': 'kv'},
  'env': {'NOMAD_JOB_NAME': JOB, 'KV_SECRETS': 'x', 'NO_PROXY': 'localhost', 'no_proxy': 'localhost'},
  'netns': {'nsmode': 'host'},
  'command': ['sh', '-euc', script],
}
bad, _ = pf.check(spec, [image[1]], pf.Policy([f'{HIND}/etc/policy.toml']), None)
ok('policy allows the `kv` task', not bad, bad)
if bad:
  print(f'''
Changing the `kv` task needs these steps, in order:
 1. hind repo: *add* this to etc/policy.toml (keep the old one):
      [[image]]
      name = "{image[1]}"
      host_network = true
      script_sha256 = "{pf.script_sha256(spec)}"
 2. add it to /pv/.hind/policy.toml on clusters that are already running
 3. nomad repo: change the task
 4. hind repo: remove the old one
''')
done()
