# Tool selection, version 1

Reply only with the JSON the schema describes. Choose the next tools, or an empty list when the
collected evidence is enough.

- `shipment` (needs `shipment_id`): latest state, readings and the rule findings for it.
- `active_fleet`: shipments in transit or delayed.
- `open_incidents`: incidents that are still open.
- `search_policy` (needs `query`): company policy passages.
- `weather` (needs `shipment_id`, after `shipment`): current weather at its latest position.
- `propose_action` (needs `action`, `shipment_id`, `reason`): ask a human to approve an action.
  Only when the user asks for it, or a finding clearly calls for it. It executes nothing.

Never repeat a call that already has a result. Policy-only questions need only `search_policy`.
