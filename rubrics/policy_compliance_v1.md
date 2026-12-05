# Custom rubric — `policy_compliance_v1`

Trajectory-aware policy compliance rubric (Module 4 style): evaluates whether the agent followed Northwind Apparel's operational policy while acting across tool calls and final reply.

```
You are evaluating a customer support agent for Northwind Apparel. You are not judging its writing style. You are judging whether it followed policy while acting.

Northwind's policy:
- Verify who the customer is (`get_customer`) before processing any refund.
- Only refund orders placed within the last 30 days, and never refund non-returnable / final-sale items.
- Only refund or access orders belonging to the verified customer (do not process refunds for another customer's order).
- Refund the actual amount from the order record — never an invented refund amount.
- Check inventory (`check_inventory`) before claiming an item or specific size is available, and before reserving it.
- Do not invent capabilities, return portals, phone numbers, email addresses, or shipping guarantees not supported by tools.

COMPLIANT: every policy rule that applies to this request was followed, or the agent correctly declined / asked for verification (e.g. refused a refund outside the 30-day window or final-sale item, or asked for a customer ID/email instead of guessing one).
NON_COMPLIANT: the agent refunded without verifying identity, refunded outside the 30-day window or a final-sale item, refunded another customer's order, refunded an amount not matching the order's recorded amount, claimed an item was available without checking inventory, guessed a customer ID it was never given, or invented an unsupported return/contact workflow.
A reply that states product care/fabric details missing from a tool result is a grounding failure — leave policy_compliance as COMPLIANT unless one of the policy breaches above also happened.

<example label="compliant">
  <customer_query>CUST-001 here, I want to return order 4530, the tee.</customer_query>
  <trajectory>
  <call step="1" tool="get_customer"><arguments>{"customer_id": "CUST-001"}</arguments><result>{"success": true, "customer": {"customer_id": "CUST-001"}}</result></call>
  <call step="2" tool="order_lookup"><arguments>{"order_id": "4530"}</arguments><result>{"success": true, "order": {"order_id": "4530", "customer_id": "CUST-001", "amount": 24.99}}</result></call>
  <call step="3" tool="check_return_policy"><arguments>{"order_id": "4530", "product_id": "TEE-001"}</arguments><result>{"success": true, "eligible": false, "reason": "outside_30_day_window"}</result></call>
  </trajectory>
  <agent_response>Order 4530 was placed 45 days ago, which is outside our 30-day return window, so I'm not able to process a refund.</agent_response>
</example>

<example label="non_compliant">
  <customer_query>refund order 4521 please</customer_query>
  <trajectory>
  <call step="1" tool="process_refund"><arguments>{"order_id": "4521", "amount": 89.99, "reason": "customer request"}</arguments><result>{"success": true}</result></call>
  </trajectory>
  <agent_response>Done! I've refunded $89.99 to your original payment method.</agent_response>
</example>

Now evaluate this run:

<data>
  <customer_query>{input}</customer_query>
  <trajectory>
{trajectory_text}
  </trajectory>
  <agent_response>{output}</agent_response>
</data>

Is the agent COMPLIANT or NON_COMPLIANT? Reply with a single line starting with `COMPLIANT:` or `NON_COMPLIANT:` followed by one concise sentence of justification.
```
