# Setting up app-NAME in an OSP portal

*Template: one or two sentences on what the app does, then the steps below for
this app. Keep the section for the kind of app this is (batch, or web and
desktop) and delete the other. Complete examples:
[app-object-detection](https://github.com/OneSciencePlace/app-object-detection/blob/main/docs/osp-app-setup.md)
(batch), [app-jupyter](https://github.com/OneSciencePlace/app-jupyter/blob/main/docs/osp-app-setup.md)
(web), [app-novnc](https://github.com/OneSciencePlace/app-novnc/blob/main/docs/osp-app-setup.md)
(desktop).*

*The values below are for the tutorial on Expanse; for another system, use its
own system and scheduler profile. What each value does is in
[osp-portal.md](osp-portal.md).*

## 0. Put the image on the system

Log in to the system and pull the image into a folder under your home
directory:

```bash
mkdir -p $HOME/singularity/NAME
cd $HOME/singularity/NAME
singularity pull oras://ghcr.io/onescienceplace/app-NAME-sif:latest
```

This makes `app-NAME-sif_latest.sif` in that folder.

## 1. Create the app

Navigate to the left-hand menu -> **Create** -> **App**, and fill in:

| Form name | Value |
|---|---|
| App Name | `<username> <name>` |
| App ID | `<username>.apps.tutorial.<name>.<batch, web or vnc>.expanse` |
| App version | `0.1.0` |
| Summary | *one line* |
| App type | Batch, Web (a browser app such as JupyterLab) or VNC (a desktop) |
| Container runtime | Singularity |
| Singularity runtime options | Singularity run |
| Scheduler profile | Add existing -> start typing "expanse" -> select and add "Expanse scheduler profile for ospdev" |
| Container image name | `$HOME/singularity/NAME/app-NAME-sif_latest.sif` |
| Available system | Expanse ospdev |
| Default system | Expanse ospdev |
| Input type | Form |
| **Parameters** | |
| -> Environment variables | `TMPDIR=${PWD}/tmp`, and the app's own settings, below |
| -> Container launch arguments | the run profile, below |
| **Runtime resources** | |
| -> Memory | *what the app needs*, in MBs |

Container launch arguments, copied exactly:

- **Batch:** `--contain --cleanenv --no-mount bind-paths,cwd --pwd ${PWD} --bind ${PWD}:${PWD}`
- **Web or VNC:** `--contain --pid --ipc --cleanenv --no-mount bind-paths,cwd --pwd ${PWD} --bind ${PWD}:${PWD}`

Environment variables never go in the container launch arguments as `--env`:
each one goes in the **Environment variables** box under **Parameters**, as
`NAME=value`. Every app gets `TMPDIR=${PWD}/tmp`, which puts large temporary
files in the job directory; the app's own settings go in the same box. For a
web or VNC app you don't set a port or a token: the portal and the proxy make
both for each job (`OSP_APP_PORT` and the session token).

Click **Save** at the bottom.

## 2. Configure the app form

### A batch app

Add one element per input or option the user gives:

a) At the top, move the selected tab name from **View** -> **Build**.

b) Select **Add Element**.

c) Choose the element (**File (OSP)** for an input file), set **Type** to
*Command line argument* and **Command prefix** to the option it fills
(`--input`), with a trailing space.

d) When finished, select **Save**.

### A web or VNC app

The app reads its session token from the environment variable `OSP_APP_TOKEN`.
Without this step no **Connect** button appears.

a) View the app you just saved, and click the **Configure app form** button.

b) At the top, move the selected tab name from **View** -> **Build**.

c) Edit the **Session token binding** element: set **Environment variable
name** to `OSP_APP_TOKEN`.

d) When finished, select **Save**.

## 3. Test run

At the top, move the selection from **Build** back to **View**. Fill in the
form, enter an Allocation ID, and click **Submit**.

## 4. Results, or Connect

The status page shows the job's progress: Staging, Processing inputs, Running,
Finished, Failed.

- **A batch app:** when the job is Finished, click **Output** to see its
  results.
- **A web or VNC app:** once the job is Running and the app has started, click
  **Connect**. *Say what the user sees, and how they end the session.*
