---
title: Saakshya
emoji: 📑
colorFrom: green
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
---

# Saakshya

Evidence-grounded IPO note and investment working. Every number in the IC note cites a page.

This Space builds the React app and the FastAPI backend into one container, seeds the Tonbo
and Govindah demo cases from recorded model answers, and serves the workspace on port 7860.

The current feature set includes the 17-section web IC note with sources, the Bedrock-only IC
note chat, a compact IC note, the 14-sheet IPO Working workbook, audit verification and the
override and revert review loop. Chat needs Amazon Bedrock configured for the deployment.

Demo users (synthetic): `meera.approver`, `kabir.approver`, `nina.viewer`. Obtain sign-in
details from the demo owner.

The primary live demo is http://saakshya.3.111.245.172.nip.io.

See [DEPLOY.md](DEPLOY.md) for the steps to create the Space. Do not upload the organiser's
confidential case package.
