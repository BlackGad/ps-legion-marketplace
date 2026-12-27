from typing import Literal, get_args

MemberMode = Literal["Full access", "Limited"]
MEMBER_MODES = list(get_args(MemberMode))
FULL_ACCESS, LIMITED = MEMBER_MODES
MODE_OPTION = "mode"

MODE_HELP = {
    FULL_ACCESS: "Everything works. An agent can change all that you can.",
    LIMITED: "Agents write only in their own places, as far as their tool can keep this. Some work may fail.",
}
