# baton tools

Every tool of baton's MCP server, grouped by what it is for. The title is what hosts show; call a tool by
its name. The server is the source of truth for each tool's inputs.

## Sessions

| Tool | What it does |
| --- | --- |
| `baton_session` | Start or resume a baton session |
| `baton_briefing` | Read the briefing |
| `baton_status` | baton status |
| `baton_status_post` | Post a status block |
| `baton_session_end` | End the session |
| `baton_agent_set` | Set your own capabilities |

## Claims

| Tool | What it does |
| --- | --- |
| `baton_check` | Check paths before editing |
| `baton_claim` | Claim a resource |
| `baton_renew` | Renew a claim |
| `baton_release` | Release a claim |
| `baton_who` | Who works on what |
| `baton_board` | Live board data |

## Handoffs

| Tool | What it does |
| --- | --- |
| `baton_handoff` | Hand off work |
| `baton_handoff_respond` | Answer a handoff |
| `baton_request_handoff` | Ask for a handoff |

## Work items and the work board

| Tool | What it does |
| --- | --- |
| `baton_tasks` | List work items |
| `baton_task_add` | Add a work item |
| `baton_task_start` | Start a work item |
| `baton_task_update` | Move or change a work item |
| `baton_task_renew` | Renew your lock of a work item |
| `baton_work_board` | The work board |
| `baton_board_move` | Move a card on the work board |

## Who does what

| Tool | What it does |
| --- | --- |
| `baton_assignments` | Your assignments |
| `baton_take` | Take work, or ask to take it |
| `baton_take_answer` | Accept or decline a take request |
| `baton_assign` | Change who does a piece of work |
| `baton_plan_work` | Who does what in a plan |
| `baton_distribute` | Preview a distribution of a plan's work |
| `baton_distribute_apply` | Apply a previewed distribution |
| `baton_team_view` | A team's people, agents, and load |
| `baton_project_overview` | A project's overview |
| `baton_standup` | What happened since a time |

## Plans

| Tool | What it does |
| --- | --- |
| `baton_plans` | List plans |
| `baton_plan_get` | Read a plan |
| `baton_plan_new` | Save a new plan |
| `baton_delivery_policy` | Read the delivery policy |

## Activities, results, and findings

| Tool | What it does |
| --- | --- |
| `baton_activity_start` | Start an activity |
| `baton_activity_record` | Record a result of an activity |
| `baton_activity_end` | End an activity |
| `baton_result_record` | Record a result |
| `baton_result_check` | Attach a check to a result |
| `baton_finding_record` | Record a finding with its citations |
| `baton_citation_check` | Report a fact check of a finding's citations |
| `baton_corpus_add` | Add an entry to a research corpus |

## Playbooks and runs

| Tool | What it does |
| --- | --- |
| `baton_playbooks` | List playbooks |
| `baton_playbook_start` | Start a playbook |
| `baton_run` | Read a progress run |
| `baton_run_carry` | Carry an orphaned run into a session |
| `baton_step` | Start, close, checkpoint, or resume a run step |
| `baton_step_approve` | Approve or reject a run step |
| `baton_schema` | Read a registry definition |

## Questions, answers, and the inbox

| Tool | What it does |
| --- | --- |
| `baton_ask` | Ask someone |
| `baton_answer` | Answer a request or decision |
| `baton_inbox` | Your inbox |

## Lessons

| Tool | What it does |
| --- | --- |
| `baton_lessons_recall` | Recall lessons |
| `baton_lesson_record` | Record a lesson |

## Search and trace

| Tool | What it does |
| --- | --- |
| `baton_search` | Search |
| `search` | Search baton |
| `fetch` | Fetch a baton record |
| `baton_trace` | Trace |
