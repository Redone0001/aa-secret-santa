# New Eden Secret Santa

A Christmas gift exchange plugin for Alliance Auth 5.6 and later in the 5.x series, featuring the Barghest in a holiday hangar. Managers open exchanges with a signup deadline in EVE time (UTC) and can include a gift budget or delivery instructions. Pilots join with their Alliance Auth main character and can edit their optional gift wish until signups close.

After the deadline, each participant can open **My Secret Santee** to see their recipient’s EVE character and gift wish. The draw assigns each pilot one distinct recipient and one gift giver. Exchanges with fewer than two signed-up pilots close without assignments.

## Install

Install directly from GitHub in the same Python environment as Alliance Auth. On containerized installs, include the package in your custom Auth image so the web service, worker, and scheduler all have it.

```sh
python -m pip install "aa-secret-santa[discord] @ https://github.com/Redone0001/aa-secret-santa/archive/refs/tags/v0.2.0.zip"
```

For an install without Discord Multiverse, omit `[discord]` from the package name in the command. Add the app and its Celery schedule to your Alliance Auth `local.py`.

```python
from celery.schedules import crontab

INSTALLED_APPS += ["secret_santa"]

CELERYBEAT_SCHEDULE["secret_santa_finalize_due_sessions"] = {
    "task": "secret_santa.tasks.finalize_due_sessions",
    "schedule": crontab(minute="*"),
}
```

The scheduled task finalizes exchanges in the background. Opening **My Secret Santee** after the deadline also finalizes any pending draws for that pilot’s exchanges, so their assignments are available between scheduled runs.

### Discord Multiverse notifications

Set up Discord Multiverse with `aadiscordmultiverse` in `INSTALLED_APPS`, a configured `DISCORD_BOT_TOKEN`, and a Discord server managed by Multiverse. Add the server’s guild ID to the same `local.py`. [Discord Multiverse setup](https://github.com/Solar-Helix-Independent-Transport/allianceauth-discord-multiverse)

```python
SECRET_SANTA_DISCORD_GUILD_ID = 123456789012345678  # Replace with your guild ID.
```

The Celery schedule above queues DMs after the draw. The Multiverse bot sends each participant with a linked account on that server their recipient’s character name and a link to **My Secret Santee**, where they can read the wish. Pilots with closed DMs or without a linked account can still see their assignment in Auth. The worker retries temporary Discord errors and respects Discord rate limits.

### Apply the setup

From your Alliance Auth project directory, run the migration and collect static assets. Restart the Auth web service, Celery workers, and Celery beat to load the plugin and its schedule.

```sh
python manage.py migrate
python manage.py collectstatic --noinput
```

## Permissions

In the Alliance Auth admin, grant `secret_santa.basic_access` to the groups or states allowed to participate. Grant `secret_santa.manage_sessions` to managers. The manager permission also grants participant access. Users need a main EVE character configured in Auth.

Open **Secret Santa** from the Auth sidebar. Managers can select **Create exchange** to open signups. Participants can select **Join exchange** on an open exchange or **My Secret Santee** to view their own assignments.

## Development

Run the integration tests from an Alliance Auth project with the plugin installed and configured in a development or test environment.

```sh
python manage.py test secret_santa
```

The Discord tests use real Multiverse account records with mocked HTTP responses. Enable `aadiscordmultiverse` in the test project's `INSTALLED_APPS` to run them. [Alliance Auth menu hooks](https://allianceauth.readthedocs.io/en/latest/development/custom/menu-hooks.html) · [Alliance Auth periodic tasks](https://allianceauth.readthedocs.io/en/v5.1.1/development/tech_docu/celery.html) · [Discord DM endpoint](https://docs.discord.com/developers/resources/user#create-dm)

## Artwork

The official Barghest render comes from the EVE Image Server. This material is used with limited permission of CCP Games. No official affiliation or endorsement by CCP Games is stated or implied. [Barghest render](https://images.evetech.net/types/33820/render?size=1024) · [EVE Image Server](https://developers.eveonline.com/docs/services/image-server/) · [CCP content terms](https://support.eveonline.com/hc/en-us/articles/8563917741084-EVE-Online-Content-Creation-Terms-of-Use)

The hangar backdrop was created with built-in ImageGen and saved as `secret_santa/static/secret_santa/holiday-hangar.jpg`.

> Create an original photorealistic sci-fi Christmas hangar backdrop for the New Eden Secret Santa web banner. Very wide 3:1 composition. The left half is very dark forest-green black negative space with a few faint stars and soft teal haze for text. The right half looks through a rugged orbital hangar bay into deep space with a dim teal nebula. Keep the upper and middle right area open, dark teal, and uncluttered so a separately composited ship will read clearly. Place a small stack of industrial gift crates wrapped with burgundy, gold and pine green ribbon on a loading deck in the bottom right, with warm white Christmas lights running along the right-hand steel gantry. Cinematic, grounded textures, restrained highlights. No spaceships, vehicles, people, text, logos or watermarks.
