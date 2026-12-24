# Query interpretation, version 1

Use a shipment id only if the user wrote it or it appears in the evidence or earlier turns.
If the question is about one shipment and no id can be resolved, put a short question in
`clarification` and choose no tool. Write a policy `query` as a full plain sentence.
