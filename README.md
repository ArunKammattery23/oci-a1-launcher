# Oracle A1 launcher

Keeps asking Oracle Cloud (Always Free) for a VM.Standard.A1.Flex VM with 4 OCPU / 24 GB / 200 GB until capacity is free.
Runs on GitHub Actions every 6 hours (each run retries for about 5h50m). When the VM exists it opens an issue named "VM is ready".

Secrets needed (Settings → Secrets and variables → Actions): `OCI_CONFIG`, `OCI_KEY`, `SSH_PUB`.
