# QUADS Self Scheduling

On QUADS 2.2.0 we introduced a new feature called `self-scheduling` which allows users to schedule their own hosts without the need of a QUADS admin to do it for them. This feature is available via the QUADS REST API and is controlled by the `ssm_enable` setting in `/opt/quads/conf/selfservice.yml` (the shipped configuration enables it).

For more details on the API, please refer to our [Swagger Documentation](https://app.swaggerhub.com/apis-docs/RedHatScale/quads/3.0.0).

* [Self-Scheduling How-To](#self-scheduling-how-to)
  * [Via REST API](#via-rest-api)
    * [Register via REST](#register-via-rest)
    * [Login via REST](#login-via-rest)
    * [Get available hosts via REST](#get-available-hosts-via-rest)
    * [Create an assignment via REST](#create-an-assignment-via-rest)
    * [Schedule a host via REST](#schedule-a-host-via-rest)
    * [Track move progress via REST](#track-move-progress-via-rest)
    * [Wait for validation via REST](#wait-for-validation-via-rest)
    * [Terminate assignment via REST](#terminate-assignment-via-rest)
  * [Via python-quads-lib](#via-python-quads-lib)
    * [Register via Python](#register-via-python)
    * [Login via Python](#login-via-python)
    * [Get available hosts via Python](#get-available-hosts-via-python)
    * [Create an assignment via Python](#create-an-assignment-via-python)
    * [Schedule a host via Python](#schedule-a-host-via-python)
    * [Track move progress via Python](#track-move-progress-via-python)
    * [Wait for validation via Python](#wait-for-validation-via-python)
    * [Terminate assignment via Python](#terminate-assignment-via-python)
  * [Via Ansible](#via-ansible)
  * [Self-Scheduling Pool by Percentage](#self-scheduling-pool-by-percentage-upgrade--rollback)

# Self-Scheduling How-To

## Via REST API

* In this example we're using the following values

| Email           | Username  | Password   | QUADS Server      |
|-----------------|-----------|------------|-------------------|
| joe@example.com | joe       | make one up| quads.example.com |

### Register via REST

```bash
curl -s -k \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{"email": "joe@example.com", "password": "a_password_here"}' \
  https://quads.example.com/api/v3/register
```

### Login via REST

```bash
export TOKEN=$(curl -s -k -X POST \
    -u "joe@example.com:a_password_here" \
    -H "Content-Type: application/json" \
    https://quads.example.com/api/v3/login/ | jq -r .auth_token)
```

### Get available hosts via REST

```bash
curl -s https://quads.example.com/api/v3/available\?can_self_schedule\=true | jq
```
  > [!TIP]
  > Additional HW [filtering](https://github.com/quadsproject/quads/blob/latest/docs/quads-host-metadata-search.md#example-hardware-filter-searches) is available via the `filter` parameter.

### Create an assignment via REST

> [!NOTE]
> The `owner` field is the username as it is on the email address but without the domain part.
>
> Passing no cloud will auto select the first available one.
>
> A JIRA ticket is created automatically if none is provided and if the service is enabled.
>
> There are other options as well like if your lab supports it like `"vlan": "620",` for an optional, routable VLAN.
>
> The `description` is limited by `ssm_description_max` (default 48) in
> `/opt/quads/conf/selfservice.yml`. The `ssm_description_prefix` (default
> `[SSM]`) is prepended server-side and does not count toward the limit.
> Longer descriptions are truncated to the limit and the response includes a
> `warning` field.

```bash
curl -s -k \
  -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"description": "Short description here", "owner": "joe", "qinq": 0, "wipe": "true"}' \
  http://quads.example.com/api/v3/assignments/self | jq
```

### Schedule a host via REST

> [!NOTE]
> Use the cloud name that was used in the assignment creation or returned in the assignment creation response.
>
> `"name": "cloud02"`
>
> Start and end dates are not required.
>
> Start date is now. The end date is the next `ssm_deadline_day`/`ssm_deadline_hour` window if it falls within `ssm_default_lifetime` days, otherwise `ssm_default_lifetime` days from now, as set in your `/opt/quads/conf/selfservice.yml` [configuration](https://github.com/quadsproject/quads/blob/latest/conf/selfservice.yml#L6).

> [!NOTE]
> Replace `host01.example.com` with any desired free host from your previous available query

```bash
curl -s -k \
  -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"cloud":"cloud02", "hostname": "host1.example.com"}' http://quads.example.com/api/v3/schedules | jq
```

> [!TIP]
> To add more than one host to your assignment run the schedule command for as many other hosts as you need.
>
> This is managed by the `ssm_host_limit` setting in `/opt/quads/conf/selfservice.yml`

> [!NOTE]
> Additionally, you can bound how many hosts of each model may be used for self-scheduling
> at any time with `ssm_model_limit` (per-model percentage overrides) and
> `ssm_model_limit_default` (default 100) in `/opt/quads/conf/selfservice.yml`. The API
> checks the pool per model on each request: self-scheduling is rejected once `pct%` of a
> model's fleet is in concurrent use, and the available hosts query (`can_self_schedule=true`)
> lists only what still has room. This is a best-effort check, not a hard concurrency
> guarantee - near-simultaneous requests can both pass before either commits. A model at 0%
> is never self-schedulable; 100% (the default) keeps today's behavior. Note: `quads
> --ls-available` and the web wiki Available page do not apply the per-model cap, the REST
> API is authoritative.

### Track move progress via REST

> [!NOTE]
> After scheduling, QUADS moves hosts through a 12-stage pipeline (switch config, IPMI, hardware prep, provisioning, validation, etc.).
>
> The progress API lets you track each host's current stage without waiting for the final `validated` flag. Users only see moves for assignments they own; admins see all moves.

Query progress for a specific host:

```bash
curl -s https://quads.example.com/api/v3/moves/progress/host1.example.com \
  -H "Authorization: Bearer $TOKEN" | jq
```

Response:

```json
{
  "id": 42,
  "host": "host1.example.com",
  "source_cloud": "cloud01",
  "target_cloud": "cloud02",
  "status": "provisioning",
  "message": "Provisioner ready",
  "error_message": null,
  "started_at": "2026-06-02T12:00:00",
  "completed_at": null
}
```

Query all active moves for your cloud:

```bash
curl -s https://quads.example.com/api/v3/moves/progress/?cloud=cloud02 \
  -H "Authorization: Bearer $TOKEN" | jq
```

> [!TIP]
> Use `watch` for a live dashboard while waiting for your environment:
> ```bash
> watch -n 10 'curl -s https://quads.example.com/api/v3/moves/progress/?cloud=cloud02 -H "Authorization: Bearer $TOKEN" | jq'
> ```

### Wait for validation via REST

> [!NOTE]
> The `assignment id` is the one returned in the assignment creation response e.g. `"assignment_id": 111,`
>
> You can poll this endpoint every so often until the assignment is validated.

```bash
curl -s http://quads.example.com/api/v3/assignments/assignment_id | jq | grep validated
```

> [!TIP]
> For granular, per-host progress while waiting, use the [move progress endpoint](#track-move-progress-via-rest) instead of polling the binary `validated` flag.

### Terminate assignment via REST

```bash
curl -s -k \
  -X POST \
  -H "Authorization: Bearer $TOKEN" \
  https://quads.example.com/api/v3/assignments/terminate/assignment_id | jq
```

## Via python-quads-lib

* Requires the [python-quads-lib](https://python-quads-lib.readthedocs.io/en/stable/readme.html#installation) library.

* In this example we're using the following values

| Username (email)| Owner     | Password   | QUADS Server      |
|-----------------|-----------|------------|-------------------|
| joe@example.com | joe       | make one up| quads.example.com |

### Register via Python
```python
from quads_lib import QuadsApi
username = "joe@example.com"
password = "a_new_password"
base_url = "https://quads.example.com"
quads = QuadsApi(username, password, base_url)
quads.register()
```

### Login via Python
```python
from quads_lib import QuadsApi
quads = QuadsApi(username, password, base_url)
quads.login()
```

> [!NOTE]
> If using the [quads-lib](https://python-quads-lib.readthedocs.io/en/latest/usage.html) with the context manager, you don't need to call the login method and the logout method will be called automatically when the context manager exits.

### Get available hosts via Python
```python
from quads_lib import QuadsApi

filter = {"can_self_schedule": True}

with QuadsApi(username, password, base_url) as quads:
    hosts = quads.filter_available(filter)
```

### Create an assignment via Python
> [!NOTE]
> The `owner` field is the username minus the `@example.com` part of the email string, e.g. `joe`
>
> The `description` is limited by `ssm_description_max` (default 48) in
> `/opt/quads/conf/selfservice.yml`. The `[SSM]` prefix is added server-side
> and does not count toward the limit. Longer descriptions are truncated to
> the limit and the response includes a `warning` field.
>
```python
from quads_lib import QuadsApi

description = "Short description here"
owner = "joe"
qinq = 0
wipe = True
payload = {
  "description": description, "owner": owner, "qinq": qinq, "wipe": wipe}

with QuadsApi(username, password, base_url) as quads:
    assignment = quads.create_self_assignment(payload)
```

### Schedule a host via Python
```python
from quads_lib import QuadsApi

payload = {"cloud":"cloud02", "hostname": "host1.example.com"}

with QuadsApi(username, password, base_url) as quads:
    quads.create_schedule(payload)
```

### Track move progress via Python

Query progress for a specific host:

```python
from quads_lib import QuadsApi

with QuadsApi(username, password, base_url) as quads:
    progress = quads.get_move_progress("host1.example.com")
    print(f"{progress['host']}: {progress['status']} - {progress.get('message', '')}")
```

Query all active moves for your cloud:

```python
from quads_lib import QuadsApi

with QuadsApi(username, password, base_url) as quads:
    moves = quads.get_all_move_progress(cloud="cloud02")
    for move in moves:
        print(f"{move['host']}: {move['status']}")
```

> [!TIP]
> The `status` field progresses through 12 stages: `pending`, `switch_config`, `ipmi_config`, `hardware_prep`, `power_on`, `provisioning`, `cleanup`, `reboot`, `post_install`, `foreman_rbac`, `validation`, `released`, then terminates as `completed` or `failed`.

### Wait for validation via Python
```python
from quads_lib import QuadsApi

while True:
  with QuadsApi(username, password, base_url) as quads:
      assignment = quads.get_active_cloud_assignment("cloud02")
      if assignment.validated:
          break
      time.sleep(1)
```

> [!TIP]
> For granular, per-host progress while waiting, use the [move progress methods](#track-move-progress-via-python) instead of polling the binary `validated` flag.

### Terminate assignment via Python
```python
from quads_lib import QuadsApi

with QuadsApi(username, password, base_url) as quads:
    quads.terminate_assignment(assignment_id)
```

## Via Ansible

* You can use our QUADS self-scheduling [Ansible playbook here](https://github.com/quadsproject/ansible-quads-ssm)
* Refer to the usage documentation there.

## Self-Scheduling Pool by Percentage (Upgrade / Rollback)

* Config: `ssm_model_limit` (per-model percentage overrides) and
  `ssm_model_limit_default` (default 100) in `/opt/quads/conf/selfservice.yml`.
* Upgrade: add the keys to `selfservice.yml` and restart `quads-server`. No database
  migration is required. With the default (100%) behavior is unchanged from before.
* Rollback: remove the keys and restart; absent keys mean 100% (no per-model pool).
* Mark your whole fleet `can_self_schedule=true` (CLI `--mod-host` / API `PATCH /hosts`)
  to let the pool pick hosts fluidly instead of a static subset.
* Behavior notes: a model set to 0% is never self-schedulable. A non-zero percentage
  always reserves at least one slot, so small fleets are never silently disabled. The
  cap is approximately the advertised percentage, rounded down to whole hosts but never
  below one for a non-zero percentage (`max(1, floor(pct/100 * fleet))`): it can
  undershoot the percentage by up to one host, and for fleets too small to yield a
  whole host at that percentage it exceeds it (e.g. 10% of a 3-host fleet allows 1 host,
  i.e. 33%). Admin batch schedules on self-service clouds are capped too, so a batch
  that exceeds the remaining pool is rejected as a whole.
