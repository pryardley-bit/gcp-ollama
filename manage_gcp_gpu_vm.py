#!/usr/bin/env python3
"""
Stop or delete the GCP GPU VM created by create_gcp_gpu_vm.py.

Reads VM details from gcp_vm_details.json (written automatically by the
create script) so no parameters need to be passed.

Usage:
    python manage_gcp_gpu_vm.py stop      # Stop the VM (saves cost, keeps disk)
    python manage_gcp_gpu_vm.py start     # Start a stopped VM
    python manage_gcp_gpu_vm.py delete    # Delete the VM and clean up details file
    python manage_gcp_gpu_vm.py status    # Show current VM status
    python manage_gcp_gpu_vm.py info      # Show saved VM details
"""

import json
import os
import sys
import time

from google.cloud import compute_v1


DETAILS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gcp_vm_details.json")


def load_details() -> dict:
    """Load VM details from the JSON file."""
    if not os.path.exists(DETAILS_FILE):
        print(f"ERROR: VM details file not found: {DETAILS_FILE}")
        print("Run create_gcp_gpu_vm.py first to create a VM.")
        sys.exit(1)

    with open(DETAILS_FILE, "r") as f:
        return json.load(f)


def wait_for_zone_operation(project: str, zone: str, operation_name: str) -> None:
    """Wait for a zone-scoped operation to complete."""
    client = compute_v1.ZoneOperationsClient()
    while True:
        op = client.get(project=project, zone=zone, operation=operation_name)
        if op.status == compute_v1.Operation.Status.DONE:
            if op.error:
                raise RuntimeError(f"Operation failed: {op.error}")
            return
        time.sleep(3)


def get_instance_status(project: str, zone: str, instance_name: str) -> str:
    """Get the current status of the VM instance."""
    client = compute_v1.InstancesClient()
    try:
        inst = client.get(project=project, zone=zone, instance=instance_name)
        return inst.status
    except Exception as e:
        if "was not found" in str(e) or "404" in str(e):
            return "NOT_FOUND"
        raise


def stop_vm(details: dict) -> None:
    """Stop the VM instance."""
    project = details["project"]
    zone = details["zone"]
    name = details["instance_name"]

    status = get_instance_status(project, zone, name)
    if status == "TERMINATED" or status == "STOPPED":
        print(f"VM '{name}' is already stopped ({status}).")
        return
    if status == "NOT_FOUND":
        print(f"VM '{name}' not found in {zone}. It may have been deleted.")
        return

    print(f"Stopping VM '{name}' in {zone}...")
    client = compute_v1.InstancesClient()
    operation = client.stop(project=project, zone=zone, instance=name)
    wait_for_zone_operation(project, zone, operation.name)
    print(f"VM '{name}' stopped successfully.")
    print("Disk is preserved. Use 'start' to resume.")


def start_vm(details: dict) -> None:
    """Start a stopped VM instance."""
    project = details["project"]
    zone = details["zone"]
    name = details["instance_name"]

    status = get_instance_status(project, zone, name)
    if status == "RUNNING":
        print(f"VM '{name}' is already running.")
        print(f"Open WebUI: {details.get('open_webui_url', 'N/A')}")
        return
    if status == "NOT_FOUND":
        print(f"VM '{name}' not found in {zone}. It may have been deleted.")
        return

    print(f"Starting VM '{name}' in {zone}...")
    client = compute_v1.InstancesClient()
    operation = client.start(project=project, zone=zone, instance=name)
    wait_for_zone_operation(project, zone, operation.name)

    # Fetch new external IP (may change after stop/start)
    inst = client.get(project=project, zone=zone, instance=name)
    new_ip = inst.network_interfaces[0].access_configs[0].nat_i_p

    # Update details file with new IP
    details["external_ip"] = new_ip
    details["open_webui_url"] = f"http://{new_ip}:{details['open_webui_port']}"
    with open(DETAILS_FILE, "w") as f:
        json.dump(details, f, indent=2)

    print(f"VM '{name}' started successfully.")
    print(f"New external IP: {new_ip}")
    print(f"Open WebUI URL:  {details['open_webui_url']}")
    print("\nNote: Open WebUI may take 1-2 minutes to become accessible.")


def delete_vm(details: dict) -> None:
    """Delete the VM instance and remove the details file."""
    project = details["project"]
    zone = details["zone"]
    name = details["instance_name"]

    status = get_instance_status(project, zone, name)
    if status == "NOT_FOUND":
        print(f"VM '{name}' not found in {zone}. It may have already been deleted.")
        if os.path.exists(DETAILS_FILE):
            os.remove(DETAILS_FILE)
            print(f"Removed details file: {DETAILS_FILE}")
        return

    print(f"Deleting VM '{name}' in {zone}...")
    print("WARNING: This will permanently destroy the VM and all its data.")
    response = input("Are you sure? (yes/no): ").strip().lower()
    if response != "yes":
        print("Cancelled.")
        return

    client = compute_v1.InstancesClient()
    operation = client.delete(project=project, zone=zone, instance=name)
    wait_for_zone_operation(project, zone, operation.name)

    os.remove(DETAILS_FILE)
    print(f"VM '{name}' deleted successfully.")
    print(f"Details file removed: {DETAILS_FILE}")


def show_status(details: dict) -> None:
    """Show the current status of the VM."""
    project = details["project"]
    zone = details["zone"]
    name = details["instance_name"]

    status = get_instance_status(project, zone, name)
    print(f"VM '{name}' status: {status}")

    if status == "RUNNING":
        client = compute_v1.InstancesClient()
        inst = client.get(project=project, zone=zone, instance=name)
        current_ip = inst.network_interfaces[0].access_configs[0].nat_i_p
        print(f"External IP:  {current_ip}")
        print(f"Open WebUI:   http://{current_ip}:{details['open_webui_port']}")


def show_info(details: dict) -> None:
    """Display saved VM details."""
    print(f"\n{'='*50}")
    for key, value in details.items():
        print(f"  {key:20s}: {value}")
    print(f"{'='*50}\n")


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("stop", "start", "delete", "status", "info"):
        print("Usage: python manage_gcp_gpu_vm.py <command>")
        print("")
        print("Commands:")
        print("  stop     Stop the VM (saves cost, keeps disk)")
        print("  start    Start a stopped VM")
        print("  delete   Delete the VM permanently")
        print("  status   Show current VM status")
        print("  info     Show saved VM details")
        sys.exit(1)

    command = sys.argv[1]
    details = load_details()

    if command == "stop":
        stop_vm(details)
    elif command == "start":
        start_vm(details)
    elif command == "delete":
        delete_vm(details)
    elif command == "status":
        show_status(details)
    elif command == "info":
        show_info(details)


if __name__ == "__main__":
    main()
