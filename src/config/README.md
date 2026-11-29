# Configuration files

Every tunable value of the monitor and the dashboard is in these files, not in the code.

| File | In git | What it holds |
|---|---|---|
| `runtime.yaml` | yes | Host timing: fault check, serial retry, reading gap, camera interval, occupancy rule, retention, online options. |
| `alerts.yaml` | yes | The communication and sensor-error timeouts. |
| `system.yaml` | yes | The dust limit (off as shipped), the limit-clear rule, the room limit and the EPA index table. |
| `online_secret.yaml` | no | Optional session key for online sign-in. The code only reads it. Without it, the dashboard makes a new key at each start. |
| `online_users.yaml` | no | Online user names, roles and PIN hashes. The `--add-user` command and the Users page make it. |

The three files in git hold no secrets. They are the safe examples, so there is no separate `config.example.yaml`.
The two files that git ignores do not exist in a fresh clone. The demo and the tests do not need them.
To make the users file, run `python src/dashboard.py --add-user NAME --role admin`.
Technical settings load once when the monitor starts. Restart the monitor after an edit.
A wrong or missing key stops the start with a message that names the key.
