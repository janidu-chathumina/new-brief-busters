# Brief Auditor local setup

This repo is the team's AWS AgentCore project for Brief Auditor. You can develop and test on your laptop while the Cloud IDE is unavailable. The current scaffold accepts a chat prompt. The Brief Auditor handler and practice scoring are the next implementation steps.

## Clone and install

Ask the team lead for the private Git repository URL and access. On macOS with [Homebrew](https://brew.sh/), run:

```sh
git clone <team-repo-url>
cd <cloned-repo-directory>
git switch -c <your-name>/<short-task>

brew install node@24 awscli uv
export PATH="$(brew --prefix node@24)/bin:$HOME/.local/bin:$PATH"
npm install --prefix "$HOME/.local/agent-battleground" aws-cdk @aws/agentcore@1.0.1
export PATH="$HOME/.local/agent-battleground/node_modules/.bin:$PATH"

node --version
aws --version
uv --version
cdk --version
agentcore --version

uv sync --project app/agent --locked --python 3.14
npm ci --prefix agentcore/cdk
```

AgentCore should report `1.0.1`. The current runtime config targets Python 3.14. If uv cannot find an interpreter, run `uv python install 3.14` and repeat the sync. Reapply the PATH lines when opening another terminal, or put them in your shell profile.

## Connect to the event account

1. Open the [Workshop Studio event dashboard](https://catalog.us-east-1.prod.workshops.aws/event/dashboard/en-US) and sign in to the event.
2. Choose **Get AWS CLI Credentials**. Paste the temporary credential block into the terminal that will run the local server.
3. Set the event region and verify that the returned account matches **AccountId** in **Event Outputs**.

```sh
export AWS_REGION=us-east-1
export AWS_DEFAULT_REGION="$AWS_REGION"
aws sts get-caller-identity --query Account --output text
```

Our event uses `us-east-1`. If your credentials expire, repeat the dashboard step. The local server needs these AWS credentials to call Bedrock.

## Connect Claude Code to workshop LiteLLM

If Claude Code is missing, install the release tested by the workshop:

```sh
curl -fsSL https://claude.ai/install.sh | bash -s 2.1.289
```

Download and verify the workshop launcher:

```sh
launcher_dir="$HOME/.local/share/agent-battleground"
asset_base='https://static.us-east-1.prod.workshops.aws/public/816f20a8-dcc7-467e-87b0-f76716be8363/assets/laptop'
mkdir -p "$launcher_dir"
curl -fLsS "$asset_base/battleground" -o "$launcher_dir/battleground"
curl -fLsS "$asset_base/battleground.sha256" -o "$launcher_dir/battleground.sha256"
(cd "$launcher_dir" && shasum -a 256 -c battleground.sha256)

launcher="$launcher_dir/battleground"
bash "$launcher" login --region "$AWS_REGION"
bash "$launcher" doctor --agent claude
bash "$launcher" claude
```

Run the launcher only after the checksum passes. If AWS lookup fails, run `bash "$launcher" setup` and paste **LiteLLMBaseUrl** and **LiteLLMApiKey** from **Workshop Studio → Event Outputs**. The key prompt is hidden and the launcher stores the key in the macOS Keychain. Start Claude through the launcher to use the workshop endpoint.

## Golden regression set

The local golden suite uses new briefs against the unchanged practice case database. See the [golden set and replay commands](tests/golden/README.md).

## Download the practice material

From the repo root, download your own copy from the event leaderboard. The `practice/` directory is ignored by Git. Read the downloaded license and keep event-only material within the event.

```sh
export DASHBOARD_URL='https://dgmikvu4hvzvz.cloudfront.net'
practice_dir='practice/brief-auditor'
mkdir -p "$practice_dir/docs" "$practice_dir/case-database"
for file in README.md LICENSE requests.jsonl answers.jsonl case-database/cases.jsonl \
  docs/practice-brief-01.pdf docs/practice-brief-02.pdf docs/practice-brief-03.pdf; do
  curl -fLsS "$DASHBOARD_URL/practice/brief-auditor/$file" -o "$practice_dir/$file" || break
done
```

See the [official Brief Auditor challenge page](https://catalog.workshops.aws/agent-battleground/en-US/getting-started/scripted-exams/brief-auditor) for the request and response contract. Keep the expected answers as test data outside model prompts.

## Test locally

Start the server from the repo root in the terminal with AWS credentials. If port 8093 is already in use, choose another port and use it in the commands below.

```sh
agentcore dev --port 8093 --agent agent
```

Wait for application startup. In another terminal, test the running server:

```sh
curl -fsS http://127.0.0.1:8093/ping
curl -fsS http://127.0.0.1:8093/invocations \
  -H 'Content-Type: application/json' \
  --data '{"prompt":"Reply with the single word OK."}'
```

Expect a healthy status and a stream containing `OK` from the current scaffold. Once the Brief Auditor handler is implemented, substitute the leaderboard URL for `https://LEADERBOARD` in each line of `requests.jsonl`, invoke one request at a time, and match the response to `answers.jsonl` by `request_id`.

Push your feature branch and open a pull request. The team integrator coordinates AWS deployments and keeps exactly one runtime tagged for scoring. Keep keys, local environment files, and downloaded practice data out of commits.

