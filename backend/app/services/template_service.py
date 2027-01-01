"""Config template service: Jinja2 rendering, variable extraction, and multi-device push.

Provides:
- extract_variables: Parse template content to find all undeclared Jinja2 variables
- render_template_bounded: Render a template with device context and custom variables
- validate_variable: Type-check a variable value against its declared type
- push_to_devices: Sequential multi-device push with pause-on-failure
- push_single_device: Two-phase safe-mode-backed push for a single device

The push logic follows the same two-phase pattern as restore_service but uses
separate file names to avoid conflicts with restore operations.
"""

import asyncio
import ipaddress
import json
import logging
import sys
from collections.abc import Sequence
from contextlib import AsyncExitStack
from datetime import datetime, timezone

from jinja2 import meta
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy import text

from app.services import backup_service, device_ssh
from app.database import AdminAsyncSessionLocal
from app.services.safe_mode import (
    SAFE_MODE_USERNAME_SUFFIX,
    UNDO_SECONDS,
    SafeModeImportError,
    SafeModeSession,
    check_reachability as _check_reachability,
)

logger = logging.getLogger(__name__)

# Sandboxed Jinja2 environment prevents template injection
_env = SandboxedEnvironment()

# Names used on the RouterOS device during template push
_TEMPLATE_RSC = "portal-template.rsc"
# Seconds to let the pushed config settle before verifying reachability.
_SETTLE_SECONDS = 60


# ---------------------------------------------------------------------------
# Variable extraction & rendering
# ---------------------------------------------------------------------------


def extract_variables(template_content: str) -> list[str]:
    """Extract all undeclared variables from a Jinja2 template.

    Returns a sorted list of variable names, excluding the built-in 'device'
    variable which is auto-populated at render time.
    """
    ast = _env.parse(template_content)
    all_vars = meta.find_undeclared_variables(ast)
    # 'device' is a built-in variable, not user-provided
    return sorted(v for v in all_vars if v != "device")


def _render_context(device: dict, custom_variables: dict[str, str]) -> dict:
    return {
        "device": {
            "hostname": device.get("hostname", ""),
            "ip": device.get("ip_address", ""),
            "model": device.get("model", ""),
        },
        **custom_variables,
    }


# Tenant-authored templates are programs. Loops, powers and string repetition
# can take unbounded CPU and memory, so request handlers render them in a
# short-lived child process with hard limits instead of on the event loop.
MAX_TEMPLATE_BYTES = 262144
MAX_RENDERED_BYTES = 1048576
RENDER_CPU_SECONDS = 2
RENDER_WALL_SECONDS = 5
RENDER_MEMORY_BYTES = 268435456

_RENDER_CHILD = """
import json, resource, sys
cpu, memory, limit = (int(value) for value in sys.argv[1:4])
resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
from jinja2 import Undefined, UndefinedError
from jinja2.sandbox import SandboxedEnvironment
class Missing(Undefined):
    # Jinja prints a missing value as nothing, which would send "servers=" to a router.
    # Tests such as "is defined" and "default()" keep working.
    __str__ = Undefined._fail_with_undefined_error
class Flag(str):
    # "false" is text, and any text counts as true in a condition.
    def __bool__(self):
        return self.lower() in ("true", "yes", "1")
job = json.load(sys.stdin)
context = job["context"]
for name in job["flags"]:
    if name in context:
        context[name] = Flag(context[name])
try:
    text = SandboxedEnvironment(undefined=Missing).from_string(job["content"]).render(context)
    if len(text.encode()) > limit:
        raise ValueError("rendered output is too large")
    result = {"ok": text}
except MemoryError:
    result = {"error": "template needs too much memory"}
except UndefinedError as exc:
    result = {"error": str(exc).replace("is undefined", "has no value")[:300]}
except Exception as exc:
    result = {"error": (type(exc).__name__ + ": " + str(exc))[:300]}
json.dump(result, sys.stdout)
"""


class TemplateRenderError(ValueError):
    """The template failed, or exceeded its CPU, memory, time or size limit."""


async def render_template_bounded(
    template_content: str,
    device: dict,
    custom_variables: dict[str, str],
    flags: Sequence[str] = (),
) -> str:
    """Render a template for one device, at a bounded cost.

    `flags` names the yes-or-no variables. Printing a value nobody supplied is
    an error, never a blank.
    """
    if len(template_content.encode()) > MAX_TEMPLATE_BYTES:
        raise TemplateRenderError("template is too large")
    job = json.dumps(
        {
            "content": template_content,
            "context": _render_context(device, custom_variables),
            "flags": list(flags),
        }
    ).encode()
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        _RENDER_CHILD,
        str(RENDER_CPU_SECONDS),
        str(RENDER_MEMORY_BYTES),
        str(MAX_RENDERED_BYTES),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(job), RENDER_WALL_SECONDS)
    except asyncio.TimeoutError:
        raise TemplateRenderError("template took too long to render") from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode != 0:
        raise TemplateRenderError("template exceeded its CPU or memory limit")
    result = json.loads(out)
    if "error" in result:
        raise TemplateRenderError(result["error"])
    return result["ok"]


def validate_variable(name: str, value: str, var_type: str) -> str | None:
    """Validate a variable value against its declared type.

    Returns None on success, or an error message string on failure.
    """
    if var_type == "string":
        return None  # any string is valid
    elif var_type == "ip":
        try:
            ipaddress.ip_address(value)
            return None
        except ValueError:
            return f"'{name}' must be a valid IP address"
    elif var_type == "subnet":
        try:
            ipaddress.ip_network(value, strict=False)
            return None
        except ValueError:
            return f"'{name}' must be a valid subnet (e.g., 192.168.1.0/24)"
    elif var_type == "integer":
        try:
            int(value)
            return None
        except ValueError:
            return f"'{name}' must be an integer"
    elif var_type == "boolean":
        if value.lower() in ("true", "false", "yes", "no", "1", "0"):
            return None
        return f"'{name}' must be a boolean (true/false)"
    return None  # unknown type, allow


# ---------------------------------------------------------------------------
# Multi-device push orchestration
# ---------------------------------------------------------------------------


async def push_to_devices(rollout_id: str) -> dict:
    """Execute sequential template push for all jobs in a rollout.

    Processes devices one at a time. If any device fails or reverts,
    remaining jobs are marked paused. Follows the same pattern as
    firmware upgrade_service.start_mass_upgrade.

    This runs as a background task (asyncio.create_task) after the
    API creates the push jobs and returns the rollout_id.
    """
    try:
        return await _run_push_rollout(rollout_id)
    except Exception as exc:
        logger.error(
            "Uncaught exception in template push rollout %s: %s",
            rollout_id,
            type(exc).__name__,
        )
        return {"completed": 0, "failed": 1, "pending": 0}


async def _claim_template_push(job_id: str) -> bool:
    """Only one rollout can use a router's upload file and rollback point at a time."""
    async with AdminAsyncSessionLocal.begin() as db:
        # Serialize the short claim, never the SSH work. Under READ COMMITTED
        # the next statement sees a competing claim that finished while we waited.
        device_id = await db.scalar(
            text("""
                SELECT d.id FROM devices d
                JOIN template_push_jobs j ON j.device_id = d.id AND j.tenant_id = d.tenant_id
                WHERE j.id = CAST(:id AS uuid) AND j.status = 'pending'
                FOR NO KEY UPDATE OF d
            """),
            {"id": job_id},
        )
        if device_id is None:
            return False

        claimed = await db.scalar(
            text("""
                UPDATE template_push_jobs j
                SET status = 'pushing', started_at = now(), heartbeat = now(), error_message = NULL
                WHERE j.id = CAST(:id AS uuid) AND j.device_id = :device AND j.status = 'pending'
                  AND NOT EXISTS (
                      SELECT FROM template_push_jobs active
                      WHERE active.tenant_id = j.tenant_id AND active.device_id = j.device_id
                        AND active.status = 'pushing'
                  )
                RETURNING j.id
            """),
            {"id": job_id, "device": device_id},
        )
        if claimed is not None:
            return True

        # A pause, stop or duplicate claim can also win. Only pause the
        # remainder if this job is still pending. Resume stays with the operator.
        await db.execute(
            text("""
                UPDATE template_push_jobs j
                SET status = 'paused', error_message = CASE WHEN j.id = target.id THEN :reason END
                FROM template_push_jobs target
                WHERE target.id = CAST(:id AS uuid) AND target.status = 'pending'
                  AND j.tenant_id = target.tenant_id AND j.rollout_id = target.rollout_id
                  AND j.status = 'pending'
            """),
            {
                "id": job_id,
                "reason": "Another template push is running on this device. Resume after it finishes.",
            },
        )
        return False


async def _run_push_rollout(rollout_id: str) -> dict:
    """Internal rollout implementation."""
    # Load all jobs for this rollout
    async with AdminAsyncSessionLocal() as session:
        result = await session.execute(
            text("""
                SELECT j.id::text, j.status, d.hostname
                FROM template_push_jobs j
                JOIN devices d ON d.id = j.device_id
                WHERE j.rollout_id = CAST(:rollout_id AS uuid)
                ORDER BY j.created_at ASC, j.id
            """),
            {"rollout_id": rollout_id},
        )
        jobs = result.fetchall()

    if not jobs:
        logger.warning("No jobs found for template push rollout %s", rollout_id)
        return {"completed": 0, "failed": 0, "pending": 0}

    completed = 0
    failed = False

    for job_id, current_status, hostname in jobs:
        if current_status != "pending":
            if current_status == "committed":
                completed += 1
            continue

        if not await _claim_template_push(job_id):
            break

        logger.info(
            "Template push rollout %s: pushing to device %s (job %s)",
            rollout_id,
            hostname,
            job_id,
        )

        from app.services.rollout_watch import watch

        async with watch("template", job_id):
            await push_single_device(job_id)

        # Check resulting status
        async with AdminAsyncSessionLocal() as session:
            result = await session.execute(
                text("SELECT status FROM template_push_jobs WHERE id = CAST(:id AS uuid)"),
                {"id": job_id},
            )
            row = result.fetchone()

        if row and row[0] == "committed":
            completed += 1
        else:
            failed = True
            async with AdminAsyncSessionLocal() as session:
                await session.execute(
                    text("""
                        UPDATE template_push_jobs SET status = 'paused'
                        WHERE rollout_id = CAST(:id AS uuid) AND status = 'pending'
                    """),
                    {"id": rollout_id},
                )
                await session.commit()
            logger.error(
                "Template push rollout %s paused: device %s %s",
                rollout_id,
                hostname,
                row[0] if row else "missing",
            )
            break

    # Count remaining pending jobs
    remaining = sum(1 for _, s, _ in jobs if s == "pending") - completed - (1 if failed else 0)

    return {
        "completed": completed,
        "failed": 1 if failed else 0,
        "pending": max(0, remaining),
    }


async def push_single_device(job_id: str) -> None:
    """Push rendered template content to a single device.

    Implements the two-phase safe-mode pattern:
    1. Pre-backup (mandatory)
    2. Upload the RSC file over SFTP
    3. Enter RouterOS Safe Mode and import the file
    4. Remove the temporary script, including on failure
    5. Wait 60s for config to settle
    6. Reachability check -> committed or reverted

    All errors are caught and recorded in the job row.
    """
    try:
        await _run_single_push(job_id)
    except Exception as exc:
        logger.error(
            "Uncaught exception in template push job %s: %s",
            job_id,
            type(exc).__name__,
        )
        await _update_job(
            job_id, status="failed", error_message=f"Unexpected error: {type(exc).__name__}"
        )


async def _run_single_push(job_id: str) -> None:
    """Internal single-device push implementation."""

    # Step 1: Load job and device info
    async with AdminAsyncSessionLocal() as session:
        result = await session.execute(
            text(f"""
                SELECT j.id, j.device_id, j.tenant_id, j.rendered_content,
                       d.ip_address, d.hostname,
                       CASE WHEN d.ssh_credential_profile_id IS NULL THEN d.encrypted_credentials END,
                       CASE WHEN d.ssh_credential_profile_id IS NULL THEN d.encrypted_credentials_transit END,
                       cp.encrypted_credentials, cp.encrypted_credentials_transit,
                       COALESCE(d.ssh_port, 22)
                FROM template_push_jobs j
                {backup_service.SSH_JOB_DEVICE_JOIN}
                WHERE j.id = CAST(:job_id AS uuid)
            """),
            {"job_id": job_id},
        )
        row = result.fetchone()

    if not row:
        logger.error("Template push job %s not found", job_id)
        return

    (
        _,
        device_id,
        tenant_id,
        rendered_content,
        ip_address,
        hostname,
        encrypted_credentials,
        encrypted_credentials_transit,
        profile_credentials,
        profile_credentials_transit,
        ssh_port,
    ) = row

    device_id = str(device_id)
    tenant_id = str(tenant_id)
    hostname = hostname or ip_address

    # The rollout claimed this job before opening the connection.

    # Step 3: Decrypt credentials (dual-read: Transit preferred, legacy fallback)
    if not (
        encrypted_credentials_transit
        or encrypted_credentials
        or profile_credentials_transit
        or profile_credentials
    ):
        await _update_job(job_id, status="failed", error_message="Device has no stored credentials")
        return

    try:
        creds = await backup_service._resolve_ssh_credentials(
            encrypted_credentials_transit,
            encrypted_credentials,
            profile_credentials_transit,
            profile_credentials,
            tenant_id,
        )
        ssh_username = creds.get("username", "")
        ssh_password = creds.get("password", "")
        private_key = creds.get("private_key", "")
    except Exception as cred_err:
        await _update_job(
            job_id,
            status="failed",
            error_message=f"Failed to decrypt credentials: {type(cred_err).__name__}",
        )
        return

    # Step 4: Mandatory pre-push backup
    logger.info("Running mandatory pre-push backup for device %s (%s)", hostname, ip_address)
    try:
        backup_result = await backup_service.run_backup(
            device_id=device_id,
            tenant_id=tenant_id,
            trigger_type="pre-template-push",
        )
        backup_sha = backup_result["commit_sha"]
        await _update_job(job_id, pre_push_backup_sha=backup_sha)
        logger.info("Pre-push backup complete: %s", backup_sha[:8])
    except Exception as backup_err:
        logger.error("Pre-push backup failed for %s: %s", hostname, type(backup_err).__name__)
        await _update_job(
            job_id,
            status="failed",
            error_message=f"Pre-push backup failed: {type(backup_err).__name__}",
        )
        return

    # Step 5: SSH to device - push config under safe mode
    committed = False
    logger.info(
        "Pushing template to device %s (%s): uploading config and applying under safe mode",
        hostname,
        ip_address,
    )

    def connect(*, safe_mode: bool = False):
        return device_ssh.connect(
            device_id,
            ip_address,
            port=ssh_port,
            username=ssh_username + SAFE_MODE_USERNAME_SUFFIX if safe_mode else ssh_username,
            **backup_service.ssh_auth_options(ssh_password, private_key),
            connect_timeout=30,
        )

    try:
        async with connect() as conn, AsyncExitStack() as upload:
            # 5a: Save the rollback point on the device. Safe mode undoes a
            #     push that cuts the session; this file is what automatic and
            #     emergency rollback load if the device drops off later. It is
            #     named after the pre-push commit and stays on the device.
            from app.services.restore_service import save_pre_push_backup

            pre_push_file = await save_pre_push_backup(conn, device_id, backup_sha)
            logger.debug("Pre-push binary backup saved on device as %s", pre_push_file)

            # 5b: Upload rendered template as RSC file via SFTP. Writing a
            #     file is not a config action, so it stays outside safe mode
            #     and leaves the whole undo buffer for the import.
            async with conn.start_sftp_client() as sftp:
                async with sftp.open(_TEMPLATE_RSC, "wb") as f:
                    # Safe Mode cannot undo file writes, including partial uploads.
                    upload.push_async_callback(_remove_template_file, conn, connect, device_id)
                    await f.write(rendered_content.encode("utf-8"))
            logger.debug("Uploaded %s to device flash", _TEMPLATE_RSC)

            # 5c: /import the config file inside a RouterOS safe-mode session.
            #     If the template severs the management path, the session dies
            #     and RouterOS undoes the import by itself — without a reboot.
            #     See app/services/safe_mode.py.
            async with connect(safe_mode=True) as safe_conn, SafeModeSession(safe_conn) as session:
                await session.import_rsc(rendered_content, filename=_TEMPLATE_RSC)
                await upload.aclose()
                logger.info("Template import completed for device %s", hostname)

                # 5d: Let the config settle, then verify on a NEW connection.
                #     It has to be a new connection: the safe-mode one is
                #     already established and would keep answering even if the
                #     device had stopped accepting anything else.
                logger.info(
                    "Template pushed to device %s - waiting %ds for config to settle",
                    hostname,
                    _SETTLE_SECONDS,
                )
                await asyncio.sleep(_SETTLE_SECONDS)
                reachable = await _check_reachability(
                    ip_address,
                    ssh_username,
                    ssh_password,
                    ssh_port,
                    device_id=device_id,
                    private_key=private_key,
                )
                if reachable:
                    await session.commit()
                    committed = True

    except Exception as push_err:
        logger.error(
            "SSH push phase failed for device %s (%s): %s",
            hostname,
            ip_address,
            type(push_err).__name__,
        )
        message = f"Config push failed during SSH phase: {type(push_err).__name__}"
        if isinstance(push_err, SafeModeImportError):
            message = (
                "RouterOS did not confirm the import. Safe Mode may still be undoing changes. "
                "Check the device before retrying."
            )
        await _update_job(job_id, status="failed", error_message=message)
        return

    if committed:
        # Step 6a: Keep the pre-push binary backup as the rollback point.
        logger.info("Device %s (%s) is reachable after push - committing", hostname, ip_address)

        # Record the push so the poller can auto-rollback if the device drops off
        # *after* safe mode's window has closed — a routing or firewall change can
        # take effect later than the reachability probe above. poller worker.go:186
        # reads this key and publishes a rollback event for 'template'.
        from app.services.push_tracker import record_push

        await record_push(
            device_id=device_id,
            tenant_id=tenant_id,
            push_type="template",
            push_operation_id=job_id,
            pre_push_commit_sha=backup_sha,
        )

        # A failed comparison must never reclassify a committed write as retryable.
        encrypted = None
        try:
            from app.services.crypto import encrypt_data_transit

            async with asyncio.timeout(45):
                after = await backup_service.capture_export(
                    ip_address,
                    ssh_port,
                    ssh_username,
                    ssh_password,
                    device_id=device_id,
                    private_key=private_key,
                )
                async with AdminAsyncSessionLocal() as db:
                    before = await backup_service.read_backup_file(
                        db, tenant_id, device_id, backup_sha
                    )
                delta = await asyncio.to_thread(export_difference, before.decode(), after)
                encrypted = await encrypt_data_transit(delta, tenant_id)
        except Exception as exc:
            logger.warning(
                "Template comparison unavailable for %s (%s)", job_id, type(exc).__name__
            )

        await _update_job(
            job_id,
            status="committed",
            export_diff=encrypted,
            completed_at=datetime.now(timezone.utc),
        )
    else:
        # Step 6b: Not committed - the router undoes the push, no reboot
        logger.warning(
            "Device %s (%s) is unreachable after push - it undoes the push by itself",
            hostname,
            ip_address,
        )
        await _settle_revert(
            job_id,
            hostname,
            (ip_address, ssh_username, ssh_password, ssh_port),
            device_id,
            private_key=private_key,
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


async def _remove_template_file(conn, reconnect, device_id: str) -> None:
    """Try the upload connection first. Never change the push verdict on cleanup failure."""
    command = f"/file remove {_TEMPLATE_RSC}"
    try:
        async with asyncio.timeout(5):
            await conn.run(command, check=True, timeout=5)
        return
    except Exception as exc:
        logger.debug("Retrying template removal for device %s (%s)", device_id, type(exc).__name__)

    try:
        async with asyncio.timeout(10), reconnect() as retry:
            await retry.run(command, check=True, timeout=5)
    except Exception as exc:
        logger.warning(
            "Could not confirm removal of %s from device %s (%s)",
            _TEMPLATE_RSC,
            device_id,
            type(exc).__name__,
        )


async def _settle_revert(
    job_id: str, hostname: str, target: tuple, device_id: str, *, private_key: str = ""
) -> None:
    """Wait for a router that a push cut off, and record what is known about it.

    It is reverted once it answers again. Until then nobody can tell.
    """
    status = "failed"
    message = (
        "Device unreachable after push, and still unreachable after the time it takes to undo "
        "the change by itself. Check it on site."
    )
    for _ in range(UNDO_SECONDS // 10 + 3):
        await asyncio.sleep(10)
        if await _check_reachability(*target, device_id=device_id, private_key=private_key):
            status = "reverted"
            message = (
                "Device unreachable after push. It undid the change without a reboot and "
                "answers again."
            )
            break
    logger.warning("Push to %s ended as %s", hostname, status)
    await _update_job(
        job_id, status=status, error_message=message, completed_at=datetime.now(timezone.utc)
    )


async def _update_job(job_id: str, **kwargs) -> None:
    """Update TemplatePushJob fields via raw SQL (background task, no RLS)."""
    sets = []
    params: dict = {"job_id": job_id}

    allowed = {
        "export_diff",
        "status",
        "started_at",
        "completed_at",
        "error_message",
        "pre_push_backup_sha",
    }
    if kwargs.keys() - allowed:
        raise ValueError("Unsupported job update field")
    for key, value in kwargs.items():
        param_name = f"v_{key}"
        if value is None and key in (
            "error_message",
            "started_at",
            "completed_at",
            "pre_push_backup_sha",
        ):
            sets.append(f"{key} = NULL")
        else:
            sets.append(f"{key} = :{param_name}")
            params[param_name] = value

    if not sets:
        return

    async with AdminAsyncSessionLocal() as session:
        await session.execute(
            text(f"""
                UPDATE template_push_jobs
                SET {", ".join(sets)}
                WHERE id = CAST(:job_id AS uuid)
            """),
            params,
        )
        await session.commit()


def export_difference(before: str, after: str) -> str:
    """Ignore ephemeral export headers. Bound comparison and response size."""
    import difflib

    def lines(value):
        if not value.strip() or len(value) > 500000 or value.count("\n") > 5000:
            raise ValueError("Incomplete or oversized export")
        return [line for line in value.splitlines() if line and not line.startswith("#")]

    old, new = lines(before), lines(after)
    if not old or not new:
        raise ValueError("No configuration")
    diff = "\n".join(difflib.unified_diff(old, new, "before", "after", lineterm=""))
    if len(diff) > 65536:
        return diff[:65536] + "\n[truncated]"
    return diff or "No differences in compact exports."
