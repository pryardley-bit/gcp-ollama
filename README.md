# GCP Ollama GPU VM

Automated provisioning of a Google Cloud VM with an NVIDIA L4 GPU, [Ollama](https://ollama.com/) LLM server, and [Open WebUI](https://github.com/open-webui/open-webui) for browser-based chat.

---

## Prerequisites

### 1. Google Cloud Account & Billing

1. Create a Google Cloud account at [https://cloud.google.com/](https://cloud.google.com/)
2. Set up a billing account at [https://console.cloud.google.com/billing](https://console.cloud.google.com/billing)
3. Note your **Billing Account ID** (format: `XXXXXX-XXXXXX-XXXXXX`) — you'll need it when creating a project

### 2. Install Google Cloud SDK

Download and install the Google Cloud SDK:

- **Windows:** Download the installer from [https://cloud.google.com/sdk/docs/install](https://cloud.google.com/sdk/docs/install)
- **macOS:** `brew install google-cloud-sdk`
- **Linux:** `curl https://sdk.cloud.google.com | bash`

After installation, restart your terminal/VS Code to ensure `gcloud` is on your PATH.

> **Note (Windows):** If `gcloud` is not on PATH after installation, use the full path:
>
> ```
> "C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
> ```

### 3. Authenticate with Google Cloud

Two authentication steps are required:

```bash
# CLI authentication (for gcloud commands)
gcloud auth login

# Application Default Credentials (for Python scripts)
gcloud auth application-default login
```

Both commands will open a browser window for you to sign in with your Google account.

### 4. Install Python Dependencies

```bash
pip install google-cloud-compute
```

### 5. Create a GCP Project (if needed)

```bash
# Create a new project
gcloud projects create YOUR-PROJECT-ID --name="Your Project Name"

# Link billing account
gcloud billing projects link YOUR-PROJECT-ID --billing-account=XXXXXX-XXXXXX-XXXXXX

# Enable Compute Engine API
gcloud services enable compute.googleapis.com --project=YOUR-PROJECT-ID

# Set as active project
gcloud config set project YOUR-PROJECT-ID

# Set quota project for ADC
gcloud auth application-default set-quota-project YOUR-PROJECT-ID
```

### 6. Request GPU Quota

New GCP projects have a **GPU quota of 0** by default. You must request an increase:

1. Go to [GCP Quotas page](https://console.cloud.google.com/iam-admin/quotas)
2. Filter by `GPUs (all regions)` or `GPUS_ALL_REGIONS`
3. Select the quota and click **Edit Quotas**
4. Request a new limit of **1** (or more)
5. Provide a justification (e.g., "Running Ollama LLM inference with Open WebUI")
6. Submit — approval can take minutes to a few business days

---

## Configuration

Copy the example config and fill in your details:

```bash
cp config.example.json config.json
```

Edit `config.json` with your settings:

```json
{
  "project_id": "your-gcp-project-id",
  "zone": "europe-west2-a",
  "instance_name": "ollama-webui-vm",
  "machine_type": "g2-standard-32",
  "ollama_model": "qwen3:8b",
  "boot_disk_size_gb": 200,
  "open_webui_port": 3000
}
```

| Setting             | Default           | Description                    |
| ------------------- | ----------------- | ------------------------------ |
| `project_id`        | _(required)_      | Your GCP project ID            |
| `zone`              | `europe-west2-a`  | Primary zone (London)          |
| `instance_name`     | `ollama-webui-vm` | VM instance name               |
| `machine_type`      | `g2-standard-32`  | Machine type (see table below) |
| `ollama_model`      | `qwen3:8b`        | Ollama model to pull           |
| `boot_disk_size_gb` | `200`             | Boot disk size in GB           |
| `open_webui_port`   | `3000`            | Port for Open WebUI            |

> **Note:** `config.json` is excluded from git via `.gitignore` to keep your project ID and settings private. Only `config.example.json` is committed.

### Available G2 Machine Types (with NVIDIA L4 GPU)

| Machine Type     | vCPUs | RAM (GB) | GPUs  | Approx. Cost/Hour |
| ---------------- | ----- | -------- | ----- | ----------------- |
| `g2-standard-4`  | 4     | 16       | 1x L4 | ~$0.75            |
| `g2-standard-8`  | 8     | 32       | 1x L4 | ~$1.50            |
| `g2-standard-12` | 12    | 48       | 1x L4 | ~$2.00            |
| `g2-standard-16` | 16    | 64       | 1x L4 | ~$2.50            |
| `g2-standard-32` | 32    | 128      | 1x L4 | ~$3.50            |

---

## Usage

### Creating a VM

```bash
# Create with defaults (qwen3:8b model)
python create_gcp_gpu_vm.py

# Specify a different model
python create_gcp_gpu_vm.py --model llama3:8b

# Specify all options
python create_gcp_gpu_vm.py --project my-project --zone us-central1-a --name my-vm --machine-type g2-standard-8 --model qwen3.5:9b
```

**What happens:**

1. A firewall rule is created to allow inbound traffic on port 3000
2. The script tries to create the VM in the primary zone
3. If the zone is out of capacity, it automatically tries fallback zones
4. A startup script installs NVIDIA drivers, Docker, Ollama, pulls the model, and starts Open WebUI
5. VM connection details are saved to `gcp_vm_details.json`

**Output example:**

```
============================================================
  Created at:     2026-03-17 17:45:30
  VM external IP: <EXTERNAL_IP>
  Zone:           europe-west2-a
  Open WebUI URL: http://<EXTERNAL_IP>:3000
  SSH:            gcloud compute ssh ollama-webui-vm --zone europe-west2-a
  Startup log:    sudo cat /var/log/startup-script.log
============================================================

  VM details saved to: gcp_vm_details.json
```

> **Important:** The startup script takes **10-15 minutes** to complete after the VM is created. Monitor progress by SSH-ing into the VM and checking the log.

### Managing the VM

All management commands read from `gcp_vm_details.json` — no parameters needed.

```bash
# Check VM status
python manage_gcp_gpu_vm.py status

# Show all saved VM details (including model name)
python manage_gcp_gpu_vm.py info

# Stop the VM (saves cost, keeps disk and data)
python manage_gcp_gpu_vm.py stop

# Start a stopped VM (external IP may change)
python manage_gcp_gpu_vm.py start

# Delete the VM permanently (prompts for confirmation)
python manage_gcp_gpu_vm.py delete
```

### Accessing Open WebUI

Once the startup script completes, open the URL shown in the output (e.g., `http://34.45.214.222:3000`) in your browser.

On first visit:

1. Create an admin account (email + password)
2. Select the model from the dropdown (e.g., `qwen3:8b`)
3. Start chatting

### SSH Access

```bash
gcloud compute ssh ollama-webui-vm --zone ZONE

# Run a command remotely
gcloud compute ssh ollama-webui-vm --zone ZONE --command "sudo docker ps"

# Check startup script progress
gcloud compute ssh ollama-webui-vm --zone ZONE --command "sudo cat /var/log/startup-script.log"

# Pull additional models
gcloud compute ssh ollama-webui-vm --zone ZONE --command "sudo HOME=/root ollama pull llama3:8b"
```

---

## Troubleshooting

### "gcloud is not recognized"

The Google Cloud SDK is not on your PATH. Either:

- Restart your terminal/VS Code after installation
- Use the full path: `"C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"`

### QUOTA_EXCEEDED for GPUs

New projects have a GPU quota of 0. Request an increase via the [GCP Quotas page](https://console.cloud.google.com/iam-admin/quotas). See [Prerequisites step 6](#6-request-gpu-quota).

### ZONE_RESOURCE_POOL_EXHAUSTED

The requested zone is out of GPU capacity. The create script automatically tries fallback zones. If all zones fail, try again later or use a different machine type.

### Open WebUI shows "This site can't be reached"

The startup script may still be running (takes 10-15 minutes). Check progress:

```bash
gcloud compute ssh ollama-webui-vm --zone ZONE --command "sudo cat /var/log/startup-script.log"
```

If the startup script completed but Docker isn't running, start the container manually:

```bash
gcloud compute ssh ollama-webui-vm --zone ZONE --command "sudo docker run -d --name open-webui --restart always --network host -v open-webui-data:/app/backend/data -e OLLAMA_BASE_URL=http://127.0.0.1:11434 -e PORT=3000 ghcr.io/open-webui/open-webui:main"
```

### Ollama "panic: $HOME is not defined"

This occurs when running `ollama pull` without `$HOME` set (e.g., in startup scripts). The create script handles this automatically by setting `export HOME=/root` before the pull command.

### Docker permission denied via SSH

Prefix Docker commands with `sudo`:

```bash
gcloud compute ssh ollama-webui-vm --zone ZONE --command "sudo docker ps"
```

---

## Cost Management

GPU VMs are expensive. Always stop or delete VMs when not in use.

| Action     | Command                              | Effect                                       |
| ---------- | ------------------------------------ | -------------------------------------------- |
| **Stop**   | `python manage_gcp_gpu_vm.py stop`   | VM stops, disk preserved, no compute charges |
| **Start**  | `python manage_gcp_gpu_vm.py start`  | VM resumes, IP may change                    |
| **Delete** | `python manage_gcp_gpu_vm.py delete` | VM and disk destroyed, no further charges    |

**Estimated costs (g2-standard-32):**

- Per hour: ~$3.50
- Per day (24h): ~$84
- Per month: ~$2,520

Stopped VMs still incur **disk storage charges** (~$0.17/GB/month for SSD), which is approximately $34/month for a 200 GB disk.

---

## Files

| File                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `create_gcp_gpu_vm.py`  | Creates the VM with Ollama and Open WebUI            |
| `manage_gcp_gpu_vm.py`  | Stops, starts, deletes, or queries the VM            |
| `config.json`           | Your configuration (gitignored, contains project ID) |
| `config.example.json`   | Template config to copy and customise                |
| `gcp_vm_details.json`   | Auto-generated VM connection details (gitignored)    |
| `README.md`             | This documentation                                   |
