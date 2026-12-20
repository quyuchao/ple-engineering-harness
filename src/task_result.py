"""Bounded structured results for subprocesses with merged stdout and stderr."""
import json
import secrets
import shlex


def decode(output, kind, marker=None):
    """Legacy logs allow only the known leading deprecation diagnostic."""
    if not isinstance(output, str):
        raise ValueError("missing task response")
    if marker is not None:
        lines=[line for line in output.split("\n") if line.startswith(marker)]
        if len(lines)!=1:
            raise ValueError("missing or duplicate task response frame")
        payload=lines[0][len(marker):]
    else:
        payload=output.strip()
        while payload.startswith("warning: The "+chr(96)+"fitz"+chr(96)+" API is deprecated"):
            payload=payload.partition("\n")[2].lstrip()
    def invalid(value):
        raise ValueError("non-finite JSON value")
    try:
        value=json.loads(payload,parse_constant=invalid)
    except (ValueError,RecursionError) as exc:
        raise ValueError("invalid or truncated task JSON") from exc
    if not isinstance(value,kind):
        raise ValueError("wrong task response type")
    return value


async def request(session, code, expression, kind, timeout=30):
    """Output from libraries can appear on either side of the one result frame."""
    marker="PLE_RESULT_"+secrets.token_hex(12)+"="
    program=(code+"\nimport json\n_ple_result="+expression+
             "\nprint("+repr("\n"+marker)+"+json.dumps(_ple_result,allow_nan=False))")
    response=await session.exec("python3 -c "+shlex.quote(program),timeout)
    if response.get("timed_out") or response.get("truncated") or response.get("exit_code")!=0:
        raise ValueError("task check failed, timed out or was truncated")
    return decode(response.get("output"),kind,marker)
