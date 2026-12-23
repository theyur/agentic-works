"""Check all dependencies, including the jobs intentionally skipped by routing."""
import json
import os

from validate_repository import registry, tool_job


def check(needs, tools):
    expected = {tool_job(tool["id"]) for tool in tools}
    if set(needs) != expected | {"detect", "validate"}:
        raise ValueError("Unexpected or missing gate dependency")
    for job in ("detect", "validate"):
        if needs[job]["result"] != "success":
            raise ValueError(f"{job} did not succeed")
    selected = json.loads(needs["detect"]["outputs"]["selection"])
    if not isinstance(selected, dict) or set(selected) != expected:
        raise ValueError("Invalid selection keys")
    failed = []
    for job, flag in selected.items():
        actual = needs[job]["result"]
        print(f"{job}: selected={flag}, result={actual}")
        if type(flag) is not bool or actual != ("success" if flag else "skipped"):
            failed.append(job)
    if failed:
        raise ValueError(f"Unexpected tool results or selection flags: {failed}")


if __name__ == "__main__":
    check(json.loads(os.environ["DEPENDENCIES"]), registry())
