#!/usr/bin/env python3
"""
Create a Google Cloud VM with NVIDIA L4 GPU, Ollama, and Open WebUI.

Prerequisites:
  1. pip install google-cloud-compute
  2. gcloud auth application-default login
  3. Enable Compute Engine API in your GCP project
  4. Sufficient GPU quota for NVIDIA L4 in the chosen zone

NOTE: L4 GPUs are only available on G2 machine types.
      g2-standard-32 provides 32 vCPUs / 128 GB RAM / 1x L4 GPU.
      There is no G2 type with exactly 8 vCPUs and 128 GB.
      Adjust MACHINE_TYPE below if needed (e.g. g2-standard-8 = 8 vCPUs / 32 GB).
"""

import argparse
from datetime import datetime
import json
import os
import time
import sys

from google.cloud import compute_v1


# ── Configuration ──────────────────────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "config.json")
VM_DETAILS_FILE = os.path.join(SCRIPT_DIR, "gcp_vm_details.json")

# Load config from config.json
if not os.path.exists(CONFIG_FILE):
    print(f"ERROR: Config file not found: {CONFIG_FILE}")
    print("Copy config.example.json to config.json and fill in your details.")
    sys.exit(1)

with open(CONFIG_FILE, "r") as _f:
    _config = json.load(_f)

PROJECT_ID = _config["project_id"]
ZONE = _config.get("zone", "europe-west2-a")
INSTANCE_NAME = _config.get("instance_name", "ollama-webui-vm")
MACHINE_TYPE = _config.get("machine_type", "g2-standard-32")
BOOT_DISK_SIZE_GB = _config.get("boot_disk_size_gb", 200)
OPEN_WEBUI_PORT = _config.get("open_webui_port", 3000)
OLLAMA_MODEL = _config.get("ollama_model", "qwen3:8b")

# Non-configurable defaults
BOOT_DISK_IMAGE = "projects/ubuntu-os-cloud/global/images/family/ubuntu-2204-lts"
NETWORK = "global/networks/default"
FIREWALL_RULE_NAME = "allow-open-webui"
FALLBACK_ZONES = [                        # Tried in order if primary zone is exhausted
    "europe-west2-b",
    "europe-west4-a",
    "europe-west4-b",
    "europe-west1-b",
    "us-central1-a",
    "us-central1-b",
    "us-east1-b",
    "us-west1-a",
]

# Startup script that runs on first boot
STARTUP_SCRIPT = r"""#!/bin/bash
set -euo pipefail
exec > /var/log/startup-script.log 2>&1
echo "=== Startup script begin $(date) ==="

# ── 1. System updates & NVIDIA driver ─────────────────────────────────────────
apt-get update -y
apt-get install -y build-essential linux-headers-$(uname -r) curl

# Install NVIDIA drivers (L4 = compute capability 8.9)
apt-get install -y nvidia-driver-535-server nvidia-utils-535-server
# Load the driver
modprobe nvidia || true

# ── 2. Install Docker & NVIDIA Container Toolkit ──────────────────────────────
curl -fsSL https://get.docker.com | bash
systemctl enable --now docker

# NVIDIA container toolkit
distribution=$(. /etc/os-release; echo $ID$VERSION_ID)
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | \
    gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L "https://nvidia.github.io/libnvidia-container/${distribution}/libnvidia-container.list" | \
    sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
    tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update -y
apt-get install -y nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker

# ── 3. Install Ollama ─────────────────────────────────────────────────────────
curl -fsSL https://ollama.com/install.sh | sh
systemctl enable --now ollama

# Wait for Ollama API to be ready
for i in $(seq 1 30); do
    curl -sf http://localhost:11434/api/tags && break
    sleep 5
done

# Pull the model (HOME must be set for ollama CLI)
export HOME=/root
ollama pull {OLLAMA_MODEL}

# ── 4. Run Open WebUI via Docker ──────────────────────────────────────────────
docker run -d \
    --name open-webui \
    --restart always \
    --network host \
    -v open-webui-data:/app/backend/data \
    -e OLLAMA_BASE_URL=http://127.0.0.1:11434 \
    -e PORT=3000 \
    ghcr.io/open-webui/open-webui:main

echo "=== Startup script complete $(date) ==="
echo "Open WebUI will be available at http://<EXTERNAL_IP>:3000"
"""


def create_firewall_rule(project: str, rule_name: str, port: int) -> None:
    """Create a firewall rule to allow inbound TCP traffic on the given port."""
    client = compute_v1.FirewallsClient()

    # Check if rule already exists
    try:
        client.get(project=project, firewall=rule_name)
        print(f"  Firewall rule '{rule_name}' already exists – skipping.")
        return
    except Exception:
        pass

    firewall = compute_v1.Firewall(
        name=rule_name,
        network=NETWORK,
        direction="INGRESS",
        allowed=[
            compute_v1.Allowed(
                I_p_protocol="tcp",
                ports=[str(port)],
            )
        ],
        source_ranges=["0.0.0.0/0"],
        target_tags=["open-webui"],
        description=f"Allow inbound TCP:{port} for Open WebUI",
    )

    operation = client.insert(project=project, firewall_resource=firewall)
    wait_for_global_operation(project, operation.name)
    print(f"  Firewall rule '{rule_name}' created (TCP:{port}).")


def create_instance(
    project: str,
    zone: str,
    instance_name: str,
    machine_type: str,
    model: str = "qwen3:8b",
) -> str:
    """Create a GCE instance with L4 GPU and return its external IP."""
    client = compute_v1.InstancesClient()

    # Boot disk
    boot_disk = compute_v1.AttachedDisk(
        auto_delete=True,
        boot=True,
        initialize_params=compute_v1.AttachedDiskInitializeParams(
            source_image=BOOT_DISK_IMAGE,
            disk_size_gb=BOOT_DISK_SIZE_GB,
            disk_type=f"zones/{zone}/diskTypes/pd-ssd",
        ),
    )

    # Network interface with external IP
    access_config = compute_v1.AccessConfig(
        name="External NAT",
        type_="ONE_TO_ONE_NAT",
    )
    network_interface = compute_v1.NetworkInterface(
        network=NETWORK,
        access_configs=[access_config],
    )

    # Guest accelerator (NVIDIA L4) – for G2 machine types the GPU is implicit,
    # but we include it explicitly for clarity / non-G2 fallback.
    gpu = compute_v1.AcceleratorConfig(
        accelerator_type=f"zones/{zone}/acceleratorTypes/nvidia-l4",
        accelerator_count=1,
    )

    # Metadata with startup script
    metadata = compute_v1.Metadata(
        items=[
            compute_v1.Items(
                key="startup-script",
                value=STARTUP_SCRIPT.replace("{OLLAMA_MODEL}", model),
            ),
        ]
    )

    # Scheduling – GPUs require maintenance policy TERMINATE
    scheduling = compute_v1.Scheduling(
        on_host_maintenance="TERMINATE",
        automatic_restart=True,
    )

    instance = compute_v1.Instance(
        name=instance_name,
        machine_type=f"zones/{zone}/machineTypes/{machine_type}",
        disks=[boot_disk],
        network_interfaces=[network_interface],
        guest_accelerators=[gpu],
        metadata=metadata,
        scheduling=scheduling,
        tags=compute_v1.Tags(items=["open-webui"]),
    )

    print(f"  Creating instance '{instance_name}' ({machine_type}) in {zone}...")
    operation = client.insert(
        project=project, zone=zone, instance_resource=instance
    )
    wait_for_zone_operation(project, zone, operation.name)
    print(f"  Instance '{instance_name}' created.")

    # Fetch external IP
    inst = client.get(project=project, zone=zone, instance=instance_name)
    external_ip = inst.network_interfaces[0].access_configs[0].nat_i_p
    return external_ip


# ── Operation waiters ──────────────────────────────────────────────────────────

def wait_for_zone_operation(project: str, zone: str, operation_name: str) -> None:
    client = compute_v1.ZoneOperationsClient()
    while True:
        op = client.get(project=project, zone=zone, operation=operation_name)
        if op.status == compute_v1.Operation.Status.DONE:
            if op.error:
                raise RuntimeError(
                    f"Operation {operation_name} failed: {op.error}"
                )
            return
        time.sleep(3)


def wait_for_global_operation(project: str, operation_name: str) -> None:
    client = compute_v1.GlobalOperationsClient()
    while True:
        op = client.get(project=project, operation=operation_name)
        if op.status == compute_v1.Operation.Status.DONE:
            if op.error:
                raise RuntimeError(
                    f"Operation {operation_name} failed: {op.error}"
                )
            return
        time.sleep(3)


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Create a GCP VM with NVIDIA L4, Ollama & Open WebUI"
    )
    parser.add_argument("--project", default=PROJECT_ID, help="GCP project ID")
    parser.add_argument("--zone", default=ZONE, help="GCP zone")
    parser.add_argument("--name", default=INSTANCE_NAME, help="VM instance name")
    parser.add_argument(
        "--machine-type", default=MACHINE_TYPE, help="GCE machine type"
    )
    parser.add_argument(
        "--model", default=OLLAMA_MODEL, help="Ollama model to pull (e.g. qwen3:8b, llama3:8b)"
    )
    args = parser.parse_args()

    if args.project == "your-gcp-project-id":
        print("ERROR: Set project_id in config.json or pass --project <id>")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  Project:      {args.project}")
    print(f"  Zone:         {args.zone}")
    print(f"  Instance:     {args.name}")
    print(f"  Machine type: {args.machine_type}")
    print(f"  GPU:          NVIDIA L4")
    print(f"  Disk:         {BOOT_DISK_SIZE_GB} GB SSD")
    print(f"  Model:        {args.model}")
    print(f"{'='*60}\n")

    print("[1/2] Creating firewall rule...")
    create_firewall_rule(args.project, FIREWALL_RULE_NAME, OPEN_WEBUI_PORT)

    print("[2/2] Creating VM instance...")
    zones_to_try = [args.zone] + [z for z in FALLBACK_ZONES if z != args.zone]
    external_ip = None
    used_zone = None

    for zone in zones_to_try:
        try:
            print(f"  Trying zone: {zone}...")
            external_ip = create_instance(
                args.project, zone, args.name, args.machine_type, args.model
            )
            used_zone = zone
            break
        except RuntimeError as e:
            if "ZONE_RESOURCE_POOL_EXHAUSTED" in str(e) or "STOCKOUT" in str(e):
                print(f"  Zone {zone} is out of capacity, trying next...")
                continue
            raise

    if external_ip is None:
        print("\nERROR: All zones exhausted. Try again later or use a different machine type.")
        sys.exit(1)

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n{'='*60}")
    print(f"  Created at:     {timestamp}")
    print(f"  VM external IP: {external_ip}")
    print(f"  Zone:           {used_zone}")
    print(f"  Open WebUI URL: http://{external_ip}:{OPEN_WEBUI_PORT}")
    print(f"  SSH:            gcloud compute ssh {args.name} --zone {used_zone}")
    print(f"  Startup log:    sudo cat /var/log/startup-script.log")
    print(f"{'='*60}")
    print("\n  NOTE: The startup script takes ~10-15 minutes to install")
    print("  drivers, Ollama, pull the model, and start Open WebUI.")
    print("  Monitor progress via SSH -> startup log path above.\n")

    # Save VM details to file for use by manage script
    vm_details = {
        "project": args.project,
        "zone": used_zone,
        "instance_name": args.name,
        "machine_type": args.machine_type,
        "model": args.model,
        "external_ip": external_ip,
        "open_webui_port": OPEN_WEBUI_PORT,
        "open_webui_url": f"http://{external_ip}:{OPEN_WEBUI_PORT}",
        "created_at": timestamp,
    }
    with open(VM_DETAILS_FILE, "w") as f:
        json.dump(vm_details, f, indent=2)
    print(f"  VM details saved to: {VM_DETAILS_FILE}\n")


if __name__ == "__main__":
    main()
