addresses {
  http = "0.0.0.0"
}

advertise {
  http = "{{ GetInterfaceIP \"eth0\" }}"
  rpc = "{{ GetInterfaceIP \"eth0\" }}"
  serf = "{{ GetInterfaceIP \"eth0\" }}"
}

# HinD only uses podman.  This is just a hint for anyone wanting to try docker instead - they'd also
# need to change `driver.allowlist` below, and mount `docker.sock` into the `hind` container.
# WARNING: bin/podman-filter doesn't work with docker, so any job could mount any path on the VM.
#
# plugin "docker" {
#   config {
#     volumes {
#       enabled = true
#     }
#   }
# }

# NOTE: only have one `nomad-driver-podman` block.  If there are more, nomad only uses the last one.
plugin "nomad-driver-podman" {
  config {
    # This is bin/podman-filter - which refuses unsafe containers, and passes the rest on to podman
    socket_path = "unix:///run/hind/podman.sock"
    # The filter needs these labels.  The driver sets them, so jobs can't fake them.
    extra_labels = ["job_name", "task_name"]

    # The filter decides which paths can be mounted
    volumes {
      enabled = true
    }
  }
}

client {
  options = {
    # Only allow containers.  Otherwise other drivers, like `exec`, are on by default.
    "driver.allowlist" = "podman"
  }
}

acl {
  enabled = true
}

server {
  default_scheduler_config {
    # default "binpack" is annoying esp. for self-hosted clusters
    scheduler_algorithm = "spread"

    # we use `memory` and `memory_max` in our `project.nomad` template
    memory_oversubscription_enabled = true
  }

  # setup for 2+ VMs to have their nomad daemons be able to talk to each other
  # echo -n THIS-GETS-REPLACED-IT-DOES-RILLY |base64
  encrypt = "VEhJUy1HRVRTLVJFUExBQ0VELUlULURPRVMtUklMTFk="
}
