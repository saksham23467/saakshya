# Live deployment and rollback

**Live URL:** [http://saakshya.3.111.245.172.nip.io](http://saakshya.3.111.245.172.nip.io)

The app runs in one Docker container on an Amazon Lightsail server. Port 80 on the host maps to
port 7860 in the container. The named volume `saakshya_storage` is mounted at `/app/storage` and
holds the SQLite database, uploaded documents and outputs. Configuration and secrets are read
from `/opt/saakshya/.env.bedrock`, which stays on the server and is never committed.

Push releases only to the private `silverbolt08/saakshya` repository. Never commit or upload
environment files, keys or database files.

## Deploy

1. Run the backend tests, frontend tests and frontend production build, then the Tonbo
   extraction evaluation ([commands](current-features.md#tonbo-extraction-accuracy)).
2. Connect to the server over SSH with your own authorized key. Back up the database and tag the
   current image:

```bash
set -e
TS=$(TZ=Asia/Kolkata date +%Y%m%d-%H%M)IST
B=/home/ubuntu/saakshya-backups
mkdir -p "$B"
PREV=$(docker inspect saakshya --format '{{.Config.Image}}')
docker exec -i saakshya /app/backend/.venv/bin/python - <<'PY'
import sqlite3
src = sqlite3.connect('file:/app/storage/saakshya.db?mode=ro', uri=True)
dst = sqlite3.connect('/tmp/pre-deploy.db')
src.backup(dst)
dst.close()
c = sqlite3.connect('/tmp/pre-deploy.db')
print(c.execute('pragma integrity_check').fetchone())
PY
docker cp saakshya:/tmp/pre-deploy.db "$B/pre-deploy-$TS.db"
docker exec saakshya rm -f /tmp/pre-deploy.db
docker tag "$PREV" "saakshya:backup-pre-deploy-$TS"
```

   To back up the whole storage volume as well (documents and outputs), archive it to the same
   backup directory.

3. On your workstation, build the frontend (`cd frontend && npm run build`). Create a small build
   context from the committed release containing `backend/saakshya`, `config`,
   `data/eval_answer_keys` and the built files as `frontend_dist`. Add this `Dockerfile`, with
   the current live image as the base:

```dockerfile
FROM saakshya:CURRENT
USER root
COPY backend/saakshya /tmp/mergebuild/backend/saakshya
COPY config /tmp/mergebuild/config
COPY data/eval_answer_keys /tmp/mergebuild/eval_answer_keys
COPY frontend_dist /tmp/mergebuild/frontend_dist
RUN rm -rf /app/frontend/dist && mkdir -p /app/frontend/dist \
 && cp -a /tmp/mergebuild/backend/saakshya/. /app/backend/saakshya/ \
 && cp -a /tmp/mergebuild/config/. /app/config/ \
 && cp -a /tmp/mergebuild/eval_answer_keys/. /app/data/eval_answer_keys/ \
 && cp -a /tmp/mergebuild/frontend_dist/. /app/frontend/dist/ \
 && rm -rf /tmp/mergebuild \
 && chown -R user:user /app/backend/saakshya /app/config /app/data/eval_answer_keys /app/frontend/dist
USER user
```

   This layered build is only for releases that use the same dependencies. If Python
   dependencies or the container runtime change, build a full image.

4. Copy the context to the server and build `saakshya:<release>-<short-sha>`. Then swap
   containers, keeping the previous one stopped under a new, unused rollback name:

```bash
docker build -t saakshya:<release>-<short-sha> .
docker stop saakshya
docker rename saakshya saakshya-pre-<release>
docker run -d --name saakshya --restart unless-stopped -p 80:7860 \
  --env-file /opt/saakshya/.env.bedrock \
  -v saakshya_storage:/app/storage \
  --add-host host.docker.internal:host-gateway \
  saakshya:<release>-<short-sha>
```

5. Sign in at the live URL, check the IC note, the workbook and the audit chain:

```bash
docker exec -w /app/backend saakshya /app/backend/.venv/bin/python -c "from saakshya.cli import app; app()" verify-audit
docker logs --tail 20 saakshya
```

The release on 29 December 2026 is named `round2c`; its previous container is kept stopped as
`saakshya-pre-round2c`.

## Roll back

On the server, stop the failing container, rename it to keep it for inspection, and restart the
previous container:

```bash
docker stop saakshya && docker rename saakshya saakshya-failed-round2c && docker rename saakshya-pre-round2c saakshya && docker start saakshya
```

Use the rollback name of the release you are undoing. Both containers use the same storage
volume, so a normal rollback keeps all data, including changes made after the deploy. Restore a
database backup only if the data itself must be reverted, because that discards later writes:
stop the container, back up the current database first, copy the backup into the volume as
`/app/storage/saakshya.db` with the same ownership, start the container and verify the audit
chain. If the old container no longer exists, run its backed-up image with the same `docker run`
options listed above.
