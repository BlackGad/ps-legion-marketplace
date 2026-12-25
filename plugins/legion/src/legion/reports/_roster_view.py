from legion.reports._name_cells import account_cell, account_tools
from legion.console import Cell, ListPiece
from legion.core._output import NO_ACCOUNTS
from legion.services.channels._status import ChannelStatus
from legion.services.status._models import AccountStatus


def account_list_piece(accounts: list[AccountStatus]) -> ListPiece:
    tools = account_tools(agent.tool for agent in accounts)
    headers = ["Account", "Tool", "Placement", "Details"]
    rows = []
    for agent in accounts:
        if agent.placement == "ssh":
            detail = f"worker {agent.worker}"
        elif agent.placement == "container":
            detail = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[agent.login_file_present]
        else:
            detail = f"legion {agent.legion_version or 'missing'}"
        row = [
            account_cell(agent.id, agent.tool, tools.get(agent.tool), tool_in_columns=True),
            Cell(agent.tool, role="muted"),
            Cell(agent.placement),
            Cell(detail),
        ]
        rows.append(row)
    return ListPiece(headers, rows, NO_ACCOUNTS)


def channel_list_piece(channels: list[ChannelStatus]) -> ListPiece:
    rows = [[Cell(channel.id, role="channel"), Cell(channel.kind), Cell(channel.guardian, role="guardian"), Cell(", ".join(channel.tools) or "none")] for channel in channels]
    empty = "No channels yet. Connect a program in legion, or add one (the Guardian must exist first): legion channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"
    return ListPiece(["Channel", "Kind", "Guardian", "Supports"], rows, empty)
