"""Projection of the available task tools into a small, turn-specific model menu."""
CORE = {"bash","read_file","write_file","edit_file","engineering_review","skill"}
SPECIALISTS = {"requirements_board","build_delivery","verify_engineering","record_evidence",
               "view_region","search_evidence","physics_case"}

def name(spec):
    return spec["function"]["name"]

class Menu:
    def __init__(self, registered):
        self.specialists = {name(t) for t in registered} & SPECIALISTS
        self.until = {}

    def open(self, tool, step):
        if tool not in self.specialists:
            raise ValueError("Available specialist tools: "+", ".join(sorted(self.specialists)))
        self.until[tool]=step+3
        return f"{tool} available for the next three turns. Request again to extend."

    def visible(self, registered, control, step):
        active={key for key,end in self.until.items() if step<=end}
        if control.phase in ("deliver","prepare","audit","improve") or control.best or control.drafts or control.request_build or control.delivery_errors:
            active.add("build_delivery")
        if control.cases.outstanding():
            active.add("physics_case")
        if any(x.startswith("probe:") for x in control.review.pending):
            active.add("verify_engineering")
        # Keep application tools and discovery functions from the task itself.
        result=[]
        for t in registered:
            key=name(t)
            if key=="engineering_skill" or key in self.specialists and key not in active:
                continue
            if key=="build_delivery":
                description=("Publish checked output from existing file or Python program. "
                             "Write TARGET or exact ZIP members under OUT. Use the same draft ID only "
                             "for unchanged design inputs. See skill(topic='delivery') for MODEL and REGISTER.")
                t=dict(t,function=dict(t["function"],description=description))
            result.append(t)
        return result
