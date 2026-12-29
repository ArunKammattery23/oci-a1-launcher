# Oracle A1 launcher

Keeps asking Oracle Cloud (Always Free) for a VM.Standard.A1.Flex VM with 1 OCPU / 6 GB / 200 GB until capacity is free, then grows it to 2 OCPU / 12 GB (the Always Free limit).
Runs on GitHub Actions every 6 hours (each run retries for about 5h50m). When the VM exists it opens an issue named "VM is ready".

Secrets needed (Settings → Secrets and variables → Actions): `OCI_CONFIG`, `OCI_KEY`, `SSH_PUB`.
