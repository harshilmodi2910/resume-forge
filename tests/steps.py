"""Which step a request to the fake AI is for: from its answer format, or for an agent from the schema of its submit tool."""
from resume_forge import rules

SCHEMAS = {"tailored_resume": rules.RESPONSE_SCHEMA, "job_requirements": rules.EXTRACTION_SCHEMA,
           "bullet_improvements": rules.IMPROVE_SCHEMA, "message": rules.MESSAGE_SCHEMA}


def step_of(request: dict) -> str:
    for t in request.get("tools") or []:
        if t["function"]["name"] == "submit":
            return next(name for name, schema in SCHEMAS.items() if schema == t["function"]["parameters"])
    return ((request.get("response_format") or {}).get("json_schema") or {}).get("name", "")
