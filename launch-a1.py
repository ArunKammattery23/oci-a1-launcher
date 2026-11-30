"""
Keeps asking Oracle Cloud for an Always Free Ampere A1 VM until capacity is available.

Uses ~/.oci/config (API key). Max free size: 4 OCPU / 24 GB RAM / 200 GB boot disk.
Run:  python deploy/oracle/launch-a1.py
Stops by itself once the VM exists (or if one with the same name already exists).
"""
import os
import sys
import time
from pathlib import Path

import oci

NAME = os.environ.get("VM_NAME", "AK23")
OCPUS = float(os.environ.get("VM_OCPUS", "4"))
MEMORY_GB = float(os.environ.get("VM_MEMORY_GB", "24"))
BOOT_GB = int(os.environ.get("VM_BOOT_GB", "200"))
SUBNET_NAME = os.environ.get("VM_SUBNET", "public subnet-apps-vcn")
SSH_PUB = Path(os.environ.get("VM_SSH_PUB", Path.home() / ".ssh" / "trimly_oracle.pub")).read_text().strip()
SHAPE = "VM.Standard.A1.Flex"
WAIT_SECONDS = int(os.environ.get("RETRY_SECONDS", "120"))
RESULT_FILE = Path(__file__).with_name("launch-a1.result.txt")


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


config = oci.config.from_file()
tenancy = config["tenancy"]  # root compartment
compute = oci.core.ComputeClient(config, timeout=(10, 90))  # launch can be slow to answer
network = oci.core.VirtualNetworkClient(config)
identity = oci.identity.IdentityClient(config)


def existing_instance():
    for inst in oci.pagination.list_call_get_all_results(compute.list_instances, tenancy).data:
        if inst.display_name == NAME and inst.lifecycle_state not in ("TERMINATED", "TERMINATING"):
            return inst
    return None


def public_ip(instance_id: str) -> str | None:
    for att in compute.list_vnic_attachments(tenancy, instance_id=instance_id).data:
        vnic = network.get_vnic(att.vnic_id).data
        if vnic.public_ip:
            return vnic.public_ip
    return None


def wait_for_ip(instance_id: str) -> None:
    log("Waiting for the VM to be RUNNING ...")
    oci.wait_until(compute, compute.get_instance(instance_id), "lifecycle_state", "RUNNING", max_wait_seconds=900)
    ip = None
    for _ in range(30):
        ip = public_ip(instance_id)
        if ip:
            break
        time.sleep(10)
    msg = f"VM {NAME} is RUNNING. Public IP: {ip}"
    log(msg)
    RESULT_FILE.write_text(msg + "\n")


inst = existing_instance()
if inst:
    log(f"VM {NAME} already exists ({inst.lifecycle_state}).")
    wait_for_ip(inst.id)
    sys.exit(0)

ad = identity.list_availability_domains(tenancy).data[0].name
subnets = [s for s in oci.pagination.list_call_get_all_results(network.list_subnets, tenancy).data if s.display_name == SUBNET_NAME]
if not subnets:
    sys.exit(f"Subnet '{SUBNET_NAME}' not found. Create the VCN with the wizard first.")
subnet = subnets[0]
images = compute.list_images(
    tenancy, operating_system="Canonical Ubuntu", operating_system_version="24.04", shape=SHAPE,
    sort_by="TIMECREATED", sort_order="DESC",
).data
images = [i for i in images if "Minimal" not in i.display_name]
if not images:
    sys.exit("No Ubuntu 24.04 image found for the A1 shape.")
image = images[0]
log(f"AD={ad} subnet={subnet.display_name} image={image.display_name}")
log(f"Requesting {SHAPE} {OCPUS:g} OCPU / {MEMORY_GB:g} GB / {BOOT_GB} GB disk, retrying every {WAIT_SECONDS}s")

details = oci.core.models.LaunchInstanceDetails(
    compartment_id=tenancy,
    availability_domain=ad,
    display_name=NAME,
    shape=SHAPE,
    shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(ocpus=OCPUS, memory_in_gbs=MEMORY_GB),
    source_details=oci.core.models.InstanceSourceViaImageDetails(image_id=image.id, boot_volume_size_in_gbs=BOOT_GB),
    create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet.id, assign_public_ip=True),
    metadata={"ssh_authorized_keys": SSH_PUB},
    is_pv_encryption_in_transit_enabled=True,
    instance_options=oci.core.models.InstanceOptions(are_legacy_imds_endpoints_disabled=True),
)

attempt = 0
wait = WAIT_SECONDS
max_run = int(os.environ.get("MAX_RUN_SECONDS", "0"))
deadline = time.time() + max_run if max_run else None
while True:
    if deadline and time.time() > deadline:
        log("Time limit for this run reached; the next scheduled run continues.")
        sys.exit(0)
    attempt += 1
    try:
        inst = compute.launch_instance(details).data
        log(f"Attempt {attempt}: SUCCESS, instance {inst.id}")
        wait_for_ip(inst.id)
        break
    except oci.exceptions.ServiceError as e:
        text = f"{e.status} {e.code}: {e.message}"
        if "capacity" in (e.message or "").lower():
            wait = WAIT_SECONDS
            log(f"Attempt {attempt}: out of capacity, retrying in {wait}s")
        elif e.status == 429:
            wait = min(wait * 2, 900)
            log(f"Attempt {attempt}: too many requests, backing off {wait}s")
        elif e.status in (500, 502, 503, 504):
            log(f"Attempt {attempt}: Oracle error {text}, retrying in {wait}s")
        else:
            log(f"Attempt {attempt}: stopping on unexpected error {text}")
            sys.exit(1)
    except Exception as e:  # network hiccup: the launch may still have gone through
        log(f"Attempt {attempt}: {type(e).__name__} (no answer from Oracle), retrying in {wait}s")
        try:
            inst = existing_instance()
        except Exception:
            inst = None
        if inst:
            log(f"VM {NAME} was created ({inst.lifecycle_state}).")
            wait_for_ip(inst.id)
            break
    time.sleep(wait)
