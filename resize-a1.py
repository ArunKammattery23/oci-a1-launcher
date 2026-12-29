"""
Grows the Always Free A1 VM to 2 OCPU / 12 GB, the most Oracle gives for free.
Keeps asking Oracle until each step has capacity. Each successful resize reboots the VM once
(IP, disk and data stay the same).

Exit codes: 0 = finished at the biggest size (or no VM yet), 3 = time limit reached, keep going.
Writes resize-a1.result.txt with one line per finished step.
"""
import os
import sys
import time
from pathlib import Path

import oci

NAME = os.environ.get("VM_NAME", "AK23")
STEPS = [(2, 12)]  # (OCPU, GB) in order; anything above 2 / 12 in total is charged on Pay As You Go
WAIT_SECONDS = int(os.environ.get("RETRY_SECONDS", "90"))
MAX_RUN = int(os.environ.get("MAX_RUN_SECONDS", "0"))
RESULT_FILE = Path(__file__).with_name("resize-a1.result.txt")


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


config = oci.config.from_file()
tenancy = config["tenancy"]
compute = oci.core.ComputeClient(config, timeout=(10, 90))


def find_vm():
    for inst in oci.pagination.list_call_get_all_results(compute.list_instances, tenancy).data:
        if inst.display_name == NAME and inst.lifecycle_state not in ("TERMINATED", "TERMINATING"):
            return inst
    return None


vm = find_vm()
if not vm:
    log(f"No VM named {NAME} yet; nothing to resize.")
    sys.exit(0)

deadline = time.time() + MAX_RUN if MAX_RUN else None
attempt = 0
wait = WAIT_SECONDS

for ocpus, mem in STEPS:
    vm = compute.get_instance(vm.id).data
    if vm.shape_config.ocpus >= ocpus:
        continue
    log(f"VM is {vm.shape_config.ocpus:g} OCPU / {vm.shape_config.memory_in_gbs:g} GB; asking for {ocpus} OCPU / {mem} GB every {WAIT_SECONDS}s")
    while True:
        if deadline and time.time() > deadline:
            log("Time limit for this run reached; the next run continues.")
            sys.exit(3)
        attempt += 1
        try:
            compute.update_instance(
                vm.id,
                oci.core.models.UpdateInstanceDetails(
                    shape_config=oci.core.models.UpdateInstanceShapeConfigDetails(ocpus=ocpus, memory_in_gbs=mem)
                ),
            )
            log(f"Attempt {attempt}: accepted, VM is restarting with {ocpus} OCPU / {mem} GB ...")
            for _ in range(90):  # up to 15 min
                time.sleep(10)
                cur = compute.get_instance(vm.id).data
                if cur.lifecycle_state == "RUNNING" and cur.shape_config.ocpus >= ocpus:
                    break
            msg = f"VM {NAME} resized to {ocpus} OCPU / {mem} GB ({cur.lifecycle_state})."
            log(msg)
            with RESULT_FILE.open("a") as f:
                f.write(msg + "\n")
            wait = WAIT_SECONDS
            break
        except oci.exceptions.ServiceError as e:
            if "capacity" in (e.message or "").lower():
                wait = WAIT_SECONDS
                log(f"Attempt {attempt}: out of capacity, retrying in {wait}s")
            elif e.status == 429:
                wait = min(wait * 2, 900)
                log(f"Attempt {attempt}: too many requests, backing off {wait}s")
            elif e.status == 409 or e.status >= 500:
                log(f"Attempt {attempt}: Oracle busy ({e.status} {e.code}), retrying in {wait}s")
            else:
                log(f"Attempt {attempt}: stopping on unexpected error {e.status} {e.code}: {e.message}")
                sys.exit(1)
        except Exception as e:
            log(f"Attempt {attempt}: {type(e).__name__} (no answer from Oracle), retrying in {wait}s")
        time.sleep(wait)

log(f"VM {NAME} is at the biggest free size (2 OCPU / 12 GB). Done.")
