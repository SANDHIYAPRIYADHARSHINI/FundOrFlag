"""Generate the scored FundOrFlag submission CSV from the kickoff inputs."""

from fundorflag.agent.cli import run_command


if __name__ == "__main__":
    run_command(sample=False)
