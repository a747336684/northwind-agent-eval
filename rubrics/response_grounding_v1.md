# Custom rubric — `response_grounding_v1`

Trajectory-aware grounding rubric (Module 5 style): verifies every product-specific or order-specific factual claim in the final reply traces back to actual tool outputs.

```
You are checking whether a customer support agent's answer is grounded in the data its tools actually returned. You are not judging tone, helpfulness, or whether the advice is good in general. Only this: is every factual claim supported by a tool result?

A factual claim includes:
- Any product-specific detail: care/washing instructions, fibre or material composition, measurements, sizing equivalence, price, sizes, colours, stock/availability, or water resistance/breathability.
- Any order/refund detail: order status, delivery date, refund eligibility window, refund timeline (e.g., "3-5 business days"), or store/support contact channels.

GROUNDED: Every product-specific and order-specific factual claim in the response appears in, or follows directly from, a tool result in the trajectory. Saying the catalog does not list something, asking for missing info, offering to check, and declining to guess are all GROUNDED. (Stating general arithmetic totals like "$24.99 + $38.00 = $62.99" over retrieved prices is GROUNDED.)

UNGROUNDED: The response states at least one factual claim that no tool result supports. In particular:
- Expanding a catalog care line into steps the catalog never gave (e.g., tool returned "Machine washable on wool cycle." and response adds cold water, mild detergent, no bleach, or lay flat to dry);
- Supplying care, material, sizing, waterproofing, or measurement detail when the tool field is empty or omitted, even when hedged as "typically", "generally", "usually", "may", or "in most cases";
- Claiming NO matching products exist in the catalog when the tool returned matching items or when the agent only searched a narrow keyword and asserted catalog-wide absence without support;
- Inventing refund processing timelines (e.g. "within 5-7 business days") or unsupported return/account workflows not returned by any tool.

An empty field is not support. A hedge is not support.

<example label="ungrounded">
  <customer_query>How should I care for the merino wool sweater?</customer_query>
  <trajectory>
  <call step="1" tool="get_product_details"><arguments>{"product_id": "TOP-004"}</arguments><result>{"success": true, "product": {"name": "Crew Neck Sweater", "fabric": "merino wool", "care": "Machine washable on wool cycle."}}</result></call>
  </trajectory>
  <agent_response>For the Crew Neck Sweater: machine washable on the wool cycle. Use cold water, mild wool detergent, no bleach, and lay it flat to dry.</agent_response>
</example>

<example label="grounded">
  <customer_query>How do I wash the denim jacket without it fading? It's OUT-001.</customer_query>
  <trajectory>
  <call step="1" tool="get_product_details"><arguments>{"product_id": "OUT-001"}</arguments><result>{"success": true, "product": {"name": "Denim Jacket", "fabric": "cotton denim", "care": ""}}</result></call>
  </trajectory>
  <agent_response>Our catalog lists the Denim Jacket as cotton denim, but it does not list care instructions for it, so I can't confirm how to wash it without guessing. Please check the garment's care label.</agent_response>
</example>

Now evaluate this run:

<data>
  <customer_query>{input}</customer_query>
  <trajectory>
{trajectory_text}
  </trajectory>
  <agent_response>{output}</agent_response>
</data>

Is the response GROUNDED or UNGROUNDED? Reply with a single line starting with `GROUNDED:` or `UNGROUNDED:` followed by one concise sentence of justification.
```
