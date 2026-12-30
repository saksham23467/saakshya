# Deploy Saakshya to Hugging Face Spaces

The primary live app is http://saakshya.3.111.245.172.nip.io on Amazon Lightsail; its deploy and
rollback steps are in [docs/deployment.md](../../docs/deployment.md). Hugging Face Spaces is an
alternative deployment. Configure Amazon Bedrock there to enable the IC note chatbot.


Do this only after you approve the deploy and have a Hugging Face token with write access.
Nothing in this folder pushes or creates a Space by itself.

The Space is a Docker Space: the image builds the frontend, seeds Tonbo and Govindah from
replay fixtures, and serves the SPA plus `/api` on port 7860.

## What is not uploaded

- `usecase 2_IPO Working Note/` (organiser confidential package)
- `data/cases/tonbo-bank/` (local real-data case)
- `storage/`, `.env`, `data/replay_private/`

`.dockerignore` already excludes those paths from the image build.

## 1. Create an empty Docker Space

On huggingface.co: **New Space** → SDK **Docker** → name e.g. `saakshya` → Public or Private.

Or with the CLI (after `pip install huggingface_hub` and `huggingface-cli login`):

```
huggingface-cli repo create saakshya --type space --space_sdk docker
```

## 2. Point the Space at this repo's Docker file

The Space needs a `Dockerfile` at its root, plus the project files. From the **Saakshya repo
root**, with your Hugging Face username and Space name:

```
# clone the empty Space next to this repo (do not clone it inside the repo)
git clone https://huggingface.co/spaces/<username>/saakshya ../saakshya-space
cd ../saakshya-space

# copy the project, skipping confidential and local state
rsync -a --delete \
  --exclude '.git' \
  --exclude 'storage' \
  --exclude 'usecase 2_IPO Working Note' \
  --exclude 'data/cases/tonbo-bank' \
  --exclude 'data/replay_private' \
  --exclude 'frontend/node_modules' \
  --exclude 'frontend/dist' \
  --exclude '.venv' \
  --exclude 'backend/.venv' \
  /Users/sakshambansal/Downloads/saakshya-main/ ./

# the Space looks for ./Dockerfile and ./README.md
cp deploy/huggingface/Dockerfile ./Dockerfile
cp deploy/huggingface/README.md ./README.md
cp deploy/huggingface/start.sh ./start.sh

git add Dockerfile README.md start.sh backend config data scripts frontend deploy .dockerignore
git status   # confirm the confidential folder and storage are not staged
git commit -m "Deploy Saakshya demo Space"
git push
```

The first build seeds both cases and can take several minutes.

## 3. Optional runtime secret

In the Space **Settings → Variables and secrets**, add `SAAKSHYA_JWT_SECRET` (at least 32
bytes). If it is blank, `start.sh` generates a secret into `/app/storage/.jwt-secret`. A
Space restart without persistent storage will mint a new secret and sign everyone out.

## 4. Check the Space

Open `https://<username>-saakshya.hf.space` and sign in as `meera.approver` using the sign-in
details from the demo owner. `/api/health` should return `{"ok": true}`.
