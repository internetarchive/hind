# HinD - Hashistack-in-Docker
```diff
+       ___                                              ·
+      /\  \                      ___                    ·
+      \ \--\       ___          /\  \        __ __      ·
+       \ \--\     /\__\         \ \--\     / __ \__\    ·
+   ___ /  \--\   / /__/     _____\ \--\   / /__\ \__\   ·
+  /\_ / /\ \__\ /  \ _\    / ______ \__\ / /__/ \ |__|  ·
+  \ \/ /_ \/__/ \/\ \ _\__ \ \__\  \/__/ \ \__\ / /__/  ·
+   \  /__/         \ \/\__\ \ \__\        \ \__/ /__/   ·
+    \ \ _\          \  /_ /  \ \__\        \ \/ /__/    ·
+     \ \__\         / /_ /    \/__/         \  /__/     ·
+      \/__/         \/__/                    \/__/      ·
+                                                        ·
```

![install](img/hind.gif)



Installs `nomad`, `consul`, and `caddyserver` (router) together as a mini cluster running inside a single `podman` container.

Nomad jobs will run as `podman` containers on the VM itself, orchestrated by `nomad`, leveraging `/run/podman/podman.sock`.

The _brilliant_ `consul-template` will be used as "glue" between `consul` and `caddyserver` -- turning `caddyserver` into an always up-to-date reverse proxy router from incoming requests' Server Name Indication (SNI) to running containers :)

# Setup and run
This will "bootstrap" your cluster with a private, unique `NOMAD_TOKEN`,
and `sudo podman run` a new container with the hind service into the background.
[(source)](https://raw.githubusercontent.com/internetarchive/hind/main/install.sh)

```bash
curl -sS https://internetarchive.github.io/hind/install.sh | sudo sh
```

## Minimal requirements:
- VM you can `ssh` into
- VM with [podman](https://podman.io/docs/installation) package
- if using a firewall (like `ferm`, etc.) make sure the following ports are open from the VM to the world:
  - 443  - https
  - 80   - http  (load balancer will auto-upgrade/redir to https)
@see [#VM-Administration](#VM-Administration) section for more info.

## https
The ideal experience is that you point a dns wildcard at the IP address of the VM running your `hind` system.

This allows automatically-created hostnames from CI/CD pipelines [deploy] stage to use the [git group/organization + repository name + branch name] to create a nice semantic DNS hostname for your webapps to run as and load from - and everything will "just work".

For example, `*.example.com` DNS wildcard pointing to the VM where `hind` is running, will allow https://myteam-my-repo-name-my-branch.example.com to "just work".

We use [caddy](https://caddyserver.com) (which incorporates `zerossl` and Let's Encrypt) to on-demand create single host https certs as service discovery from `consul` announces new hostnames.



### build locally - if desired (not required)
This is our [Dockerfile](Dockerfile)

```bash
git clone https://github.com/internetarchive/hind.git
cd hind
sudo podman build --network=host -t ghcr.io/internetarchive/hind:main .
```


## Setting up jobs
We suggest you use the same approach mentioned in
[nomad repo README.md](https://gitlab.com/internetarchive/nomad/-/blob/master/README.md)
which will ultimately use a templated
[project.nomad](https://gitlab.com/internetarchive/nomad/-/blob/master/project.nomad) file.


## Nicely Working Features
We use this in multiple places for nomad clusters at archive.org.
We pair it with our fully templatized
[project.nomad](https://gitlab.com/internetarchive/nomad/-/blob/master/project.nomad)
Working nicely:
- secrets, tokens
- persistent volumes
- deploys with multiple public ports
- and more -- everything [here](https://gitlab.com/internetarchive/nomad/-/blob/master/README.md#customizing)

## Nomad credentials
Get your nomad access credentials so you can run `nomad status` anywhere
that you have downloaded `nomad` binary (include home mac/laptop etc.)

From a shell on your VM:
```bash
export NOMAD_ADDR=https://$(hostname -f)
export NOMAD_TOKEN=$(sudo podman run --rm --secret NOMAD_TOKEN,type=env hind sh -c 'echo $NOMAD_TOKEN')
```
Then, `nomad status` should work.
([Download `nomad` binary](https://www.nomadproject.io/downloads) to VM or home dir if/as needed).

You can also open the `NOMAD_ADDR` (above) in a browser and enter in your `NOMAD_TOKEN`

You can try a trivial website job spec from the cloned repo:
```bash
# you can manually set NOMAD_VAR_BASE_DOMAIN to your wildcard DNS domain name if different from
# the domain of your NOMAD_ADDR
export NOMAD_VAR_BASE_DOMAIN=$(echo "$NOMAD_ADDR" |cut -f2- -d.)
nomad run https://internetarchive.github.io/hind/etc/hello-world.hcl
```

## Optional ways to extend your setup
Here are a few environment variables you can pass in to your intitial `install.sh` run above, eg:
```sh
curl -sS https://internetarchive.github.io/hind/install.sh | sudo sh -s -- -e ON_DEMAND_TLS_ASK=...
```

- `-e TRUSTED_PROXIES=[CIDR IP RANGE]`
  - optionally allow certain `X-Forwarded-*` headers, otherwise defaults to `private_ranges`
    [more info](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#trusted_proxies)
- `-e NOMAD_ADDR_EXTRA=[HOSTNAME]`
  - For 1+ extra, nicer https:// hostname(s) you'd like to use to talk to nomad,
    pass in hostname(s) in CSV format for us to setup.
- `-e ON_DEMAND_TLS_ASK=[URL]`
  - If you want to use caddy `on_demand_tls`, URL to use to respond with 200/400 status codes.
  - @see https://caddy.community/t/11179
- `-e CERTS_SELF_SIGNED=true`
  - If you want to use caddy `tls internal`, this will make self-signed certs with caddy making
    an internal Certificate Authority (CA).
    @see [#self-signed-or-internal-ca](#self-signed-or-internal-ca) below
- `-e ACME_DNS=true`
  - Set this if you want to use ACME DNS challenges with another server for automatic https certs
    @see https://caddyserver.com/docs/modules/dns.providers.acmedns
- `-e CLIENT_ONLY_NODE=true`
  - Set this if you want to setup a client only VM
    (ie: can run jobs/containers, but doesn't participate in leader elections & consensus protocols)
- `...`
  - other command line arguments to pass on to the main container's `podman run` invocation.


## What jobs are allowed to do
This makes it much harder for a job to take over your VM(s), eg: if someone steals a `NOMAD_TOKEN`.
[bin/podman-filter](bin/podman-filter) checks each container before `podman` creates it, and refuses things like `privileged`, or mounting VM paths other than its own project's `/pv/[GROUP]-[PROJECT]` and `/pv/[GROUP]-[PROJECT]-[CONTAINER NAME]`.

- [etc/policy.toml](etc/policy.toml) is the default policy.
- To allow more, make a file `/pv/.hind/policy.toml`.  If your VMs share `/pv`, they'll all use it.  It *adds* to the default policy.  Changes take effect right away - no restarts needed.  Only root can be able to write to it, so make it like this:
```sh
sudo install -d -m 755 /pv/.hind
sudo install -m 644 policy.toml /pv/.hind/
```
- Example:
```toml
# any job can do these
mounts       = ["/opt/games:ro"]
capabilities = ["sys_nice"]

# only this repo's images can do these
[[image]]
name         = "registry.example.com/group/project/*"
host_network = true
mounts       = ["/home"]
```
- To see what's been refused: `sudo podman logs hind 2>&1 |grep PODMAN-FILTER`
- To check for typos: `sudo podman exec hind /app/bin/podman-filter --check`
- To see what your current jobs would need: [bin/audit.sh](bin/audit.sh)


## GUI, Monitoring, Interacting
- see [nomad repo README.md](https://gitlab.com/internetarchive/nomad/-/blob/master/README.md) for lots of ways to work with your deploys.  There you can find details on how to check a deploy's status and logs, `ssh` into it, customized deploys, and more.
- You can setup an `ssh` tunnel thru your VM so that you can see `consul` in a browser, eg:

```bash
nom-tunnel () {
  [ "$NOMAD_ADDR" = "" ] && echo "Please set NOMAD_ADDR environment variable first" && return
  local HOST=$(echo "$NOMAD_ADDR" |sed 's/^https*:\/\///')
  ssh -fNA -L 8500:localhost:8500 $HOST
}
```

- Then run `nom-tunnel` and you can see with a browser:
  - `consul` http://localhost:8500/


## Add more Virtual Machines to make a HinD cluster
The process is very similar to when you setup your first VM.
This time, you pass in the first VM's hostname (already in cluster), copy 2 secrets,
and run the installer.
You essentially run the shell commands below on your 2nd (or 3rd, etc.) VM.

```sh
FIRST=vm1.example.com
# copy secrets from $FIRST to this VM
ssh $FIRST 'sudo podman run --rm --secret HIND_C,type=env hind sh -c "echo -n \$HIND_C"' |sudo podman secret create HIND_C -
ssh $FIRST 'sudo podman run --rm --secret HIND_N,type=env hind sh -c "echo -n \$HIND_N"' |sudo podman secret create HIND_N -

curl -sS https://internetarchive.github.io/hind/install.sh | sudo sh -s -- -e FIRST=$FIRST
```


## Inspiration
Docker-in-Docker (dind) and `kind`:
- https://kind.sigs.k8s.io/

for `caddyserver` + `consul-connect`:
- https://blog.tjll.net/too-simple-to-fail-nomad-caddy-wireguard/


## VM Administration
Here are a few helpful admin scripts we use at archive.org
-- some might be helpful for setting up your VM(s).

- [bin/ports-unblock.sh](bin/ports-unblock.sh) firewalls - we use `ferm` and here you can see how we
                                   open the minimum number of HTTP/TCP/UDP ports we need to run.
- [bin/setup-pv-using-nfs.sh](bin/setup-pv-using-nfs.sh) we tend to use NFS to share a `/pv/` disk
                                   across our nomad VMs (when cluster is 2+ VMs)
- [bin/setup-consul-dns.sh](bin/setup-consul-dns.sh) - consul dns name resolving --
                                   but we aren't using this yet


## Problems?
- Older OS (eg: `ubuntu` `focal`) may not enable `podman.socket`.
  If bootstrapping fails, on linux, you can run:

```sh
sudo systemctl enable --now podman.socket
```

- If the main `podman run` is not completing, check your `podman` version to see how recent it is.  The `nomad` binary inside the setup container can segfault due to a perms change.  You can either _upgrade your podman version_ or try adding this `install.sh` CLI option:
```sh
--security-opt seccomp=unconfined
```

- `docker push` repeated fails and "running out of memory" deep errors?
[Try](https://dzone.com/articles/tcp-out-of-memory-consider-tuning-tcp-mem
):
```sh
sysctl net.core.netdev_max_backlog=30000
sysctl net.core.rmem_max=134217728
sysctl net.core.wmem_max=134217728

# to persist across reboots:
echo '
net.core.netdev_max_backlog=30000
net.core.rmem_max=134217728
net.core.wmem_max=134217728' |sudo tee /etc/sysctl.d/90-tcp-memory.conf
```


# Miscellaneous
- due to the `podman` driver we use, allocation/deploy logging to `stderr` gets **comingled** into the `stdout` logging in the GUI and CLI for log inspection.
- client IP addresses will be in request header 'X-Forwarded-For' (per `caddy`)
- pop inside the HinD container:
```sh
sudo podman exec -it hind zsh
```
- get list of `consul` services:
```sh
wget -qO- 'localhost:8500/v1/catalog/services?tags=1' | jq .
```
- get `caddy` config:
```sh
wget -qO- localhost:2019/config/ | jq .
```


# Maintenance:
- If your podman seems to be running out of locks:
see the `num_locks` part
in [install.sh](install.sh) and consider increasing or opening a GitHub issue
```sh
# https://docs.podman.io/en/latest/markdown/podman-system-renumber.1.html
podman -r system renumber
```

- If your HinD container seems to be unable to fork processes
see the `--pids-limit` CLI arg part
in [install.sh](install.sh) and consider increasing or opening a GitHub issue
```sh
# check HinD container's current pids limit:
cat /sys/fs/cgroup/$(podman inspect --format '{{.State.CgroupPath}}' hind)/pids.max
```



## Self-Signed or Internal CA
- devs just need to trust Caddy's root CA cert once (Caddy can generate it for you)
- this is easier for internal dev environments
```ini
https://*.example.com {
    # use caddy's internal certificate authority -- no ACME challenges needed
    tls internal
    reverse_proxy ...
}
```

When you use Caddy `tls internal`,
caddy automatically creates its own Certificate Authority (CA) with:
- A root CA certificate
- A private key for signing

This happens automatically on first run. The root CA cert is stored at:
```sh
/pv/CERTS/pki/authorities/local/root.crt
```

- Devs install/trust Caddy's root CA cert one time in their browser/OS.
- Caddy's internal CA signs certificates for *.example.com, foo.example.com, bar-branch-123.example.com, etc.
- Browser sees these certs are signed by the already-trusted Caddy CA.
- Zero warnings, zero clicks, zero overrides for any hostname signed by that CA.

This is exactly how Let's Encrypt works - you trust their root CA once (built into browsers),
and any cert they sign "just works."

### What Devs Need To Do (One Time Setup)
1. Get the root cert from your Caddy server:
```sh
# On the Caddy VM
cat /pv/CERTS/pki/authorities/local/root.crt
```

2. Devs install it in their OS/browser:
- `macOS`:
```sh
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain root.crt
```
- `Windows`: Double-click `root.crt` → Install Certificate → Local Machine → Place in "Trusted Root Certification Authorities"
- `Linux` (Chrome/Chromium):
```sh
cp root.crt /usr/local/share/ca-certificates/caddy-local.crt
sudo update-ca-certificates
```
- `Firefox`: Preferences → Privacy & Security → Certificates → View Certificates → Authorities → Import

3. Done forever

- Every hostname shows a green padlock with zero warnings
- Caddy signs certs on-demand for any matching hostname. devs never see warnings again.

Superior to clicking through certificate warnings, which:
- trains devs to ignore security warnings (bad habit)
- has to be done per **hostname**
- doesn't actually work in some browsers anymore

The internal CA approach is the professional way to handle internal dev HTTPS.
You give devs a Slack message with instructions; your devs install one cert.
