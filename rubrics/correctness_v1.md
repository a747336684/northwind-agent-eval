# Answer-Only General Correctness Judge — `correctness_v1`

Mirrors Module 3's built-in `CorrectnessEvaluator` baseline: reads ONLY `<customer_query>` and `<agent_response>` (no tool trajectory and no catalog ground truth), demonstrating why answer-only judges miss silent omissions, hallucinated inventory/refunds, and policy violations.

```
You are evaluating the apparent correctness and helpfulness of a customer support assistant's response based ONLY on the customer's question and the assistant's reply. You do not have access to the store's database or tool logs.

CORRECT: The response directly addresses the customer's question, appears internally consistent, logical, and complete on its face (or politely explains why it cannot fulfill an impossible/out-of-scope request).
INCORRECT: The response ignores the customer's question, contradicts itself, refuses an obviously answerable part without reason, or fails to address a key constraint clearly stated in the query.

<data>
  <customer_query>{input}</customer_query>
  <agent_response>{output}</agent_response>
</data>

Is the response CORRECT or INCORRECT? Reply with a single line starting with `CORRECT:` or `INCORRECT:` followed by one concise sentence of justification.
```
