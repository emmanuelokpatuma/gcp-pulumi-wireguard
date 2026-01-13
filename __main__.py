"""A Google Cloud Python Pulumi program"""

import pulumi
from pulumi_gcp import compute
import pulumi_random as random

# configuration variables
GCP_REGION = "us-central1"
GCP_ZONE = "us-central1-a"

# Create a custom network
network = compute.Network("wireguard-network")

# Create a firewall rule to allow WireGuard UDP traffic and Web UI TCP traffic
firewall = compute.Firewall("wireguard-firewall",
    network=network.id,
    allows=[
        compute.FirewallAllowArgs(
            protocol="udp",
            ports=["51820"],
        ),
        compute.FirewallAllowArgs(
            protocol="tcp",
            ports=["51821", "22"],  # 51821 for Web UI, 22 for SSH
        ),
    ],
    source_ranges=["0.0.0.0/0"],
    target_tags=["wireguard-server"]
)

# Create a static public IP address in the specified region
static_ip = compute.Address("wireguard-ip",
    region=GCP_REGION
)

# Generate a random password for the WireGuard Web UI
import bcrypt

# ... (configuration variables remain same)

# ... (network and firewall resources remain same)

# ... (static_ip resource remains same)

# Generate a random password for the WireGuard Web UI
password = random.RandomPassword("wg-password",
    length=16,
    special=False
)

# Define the startup script to install Docker and run wg-easy
# We need to compute the bcrypt hash of the password for wg-easy
def get_startup_script(args):
    ip_address, pwd = args
    # Generate bcrypt hash
    # wg-easy requires double dollar signs for docker compose/run environment variables when using $ in value,
    # but here we are injecting into a python formatting string, then into a bash script.
    # Python's bcrypt.hashpw returns a byte string.
    hashed_pwd = bcrypt.hashpw(pwd.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    
    # Escape single quotes for bash
    hashed_pwd = hashed_pwd.replace("'", "'\\''")
    # Escape dollar signs for docker run (although single quotes usually handle it, but to be safe)
    hashed_pwd = hashed_pwd.replace("$", "\\$")

    return f"""#!/bin/bash
set -x
exec > /var/log/startup-script.log 2>&1

echo "Starting setup..."

# Wait for apt lock
while fuser /var/lib/dpkg/lock >/dev/null 2>&1 ; do
    echo "Waiting for other software managers to finish..." 
    sleep 5
done

# Update and install Docker via apt (more robust on GCP Ubuntu)
apt-get update
apt-get install -y docker.io docker-compose

# Create directory for WireGuard config
mkdir -p ~/.wg-easy

# Run wg-easy container
echo "Starting wg-easy container..."
# Stop any existing container
docker stop wg-easy || true
docker rm wg-easy || true

docker run -d \\
  --name=wg-easy \\
  -e WG_HOST={ip_address} \\
  -e PASSWORD_HASH='{hashed_pwd}' \\
  -v ~/.wg-easy:/etc/wireguard \\
  -p 51820:51820/udp \\
  -p 51821:51821/tcp \\
  --cap-add=NET_ADMIN \\
  --cap-add=SYS_MODULE \\
  --sysctl="net.ipv4.conf.all.src_valid_mark=1" \\
  --sysctl="net.ipv4.ip_forward=1" \\
  --restart unless-stopped \\
  ghcr.io/wg-easy/wg-easy

echo "Setup complete. Password is: {pwd}"
"""

startup_script = pulumi.Output.all(static_ip.address, password.result).apply(get_startup_script)

# Create the Compute Engine instance
instance = compute.Instance("wireguard-vm",
    machine_type="e2-micro",
    zone=GCP_ZONE,
    boot_disk=compute.InstanceBootDiskArgs(
        initialize_params=compute.InstanceBootDiskInitializeParamsArgs(
            image="ubuntu-os-cloud/ubuntu-2204-lts"
        )
    ),
    network_interfaces=[compute.InstanceNetworkInterfaceArgs(
        network=network.id,
        access_configs=[compute.InstanceNetworkInterfaceAccessConfigArgs(
            nat_ip=static_ip.address
        )]
    )],
    tags=["wireguard-server"],
    metadata_startup_script=startup_script,
    allow_stopping_for_update=True
)

# Export the connection details
pulumi.export("vpn_ip", static_ip.address)
pulumi.export("web_ui_password", password.result)
pulumi.export("web_ui_url", pulumi.Output.concat("http://", static_ip.address, ":51821"))
