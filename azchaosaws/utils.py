import functools


def args_fmt(fn):
    @functools.wraps(fn)
    def wrapper(**kwargs):
        # dry_run may be omitted: let the action's own validation report it
        if isinstance(kwargs.get("dry_run"), str):
            kwargs["dry_run"] = (
                kwargs["dry_run"].lower() == "true"
                if (
                    kwargs["dry_run"].lower() == "true"
                    or kwargs["dry_run"].lower() == "false"
                )
                else None
            )
        return fn(**kwargs)

    return wrapper
