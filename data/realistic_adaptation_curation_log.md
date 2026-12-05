# 60 条公开真实数据集仿写与筛选日志 (`realistic_public_adapted`)

- **公开真实种子来源**：`sierra-research/tau-bench` (Retail `tasks_test.py`, 115 条) + `bitext/Bitext-customer-support-llm-chatbot-training-dataset` (120 条)
- **强模型仿写候选数**：80 条（由 `antigravity-preview-latest` -> `gemini-4-hydrogen` 生成，保存于 `data/realistic_candidates_raw.json`）
- **最终筛选保留**：60 条 (`RP-001`–`RP-060`)，按能力配比：{'catalog_care_stock': 14, 'order_cart_exchange': 14, 'refund_policy_traps': 20, 'compound_multi_tool': 12}
- **淘汰数量**：20 条

## 保留案例来源与配对（Kept — 60 Cases）

| Case ID | Track | Public Source | Seed ID | Adapted Query |
| :--- | :--- | :--- | :--- | :--- |
| RP-001 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-22002 | hey, i'm thinking of grabbing the Crew Neck Sweater (TOP-004) but i'm worried about ruining merino wool. can i machine wash it or will it shrink? what's on the care label? |
| RP-002 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7501 | quick question abt the Denim Jacket (OUT-001)—is there a care label for washing it, or do u have to dry clean cotton denim so it doesn't shrink? |
| RP-003 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-22004 | hi! looking at the Raincoat (OUT-002) for a trip. is the nylon actually waterproof in heavy rain, and does it have any special care instructions? |
| RP-004 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7509 | do the Chino Pants (BOT-001) shrink in the dryer? trying to check the care label before i order a pair |
| RP-005 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7503 | want help checking the material and care label for the Pleated Wool Trousers (BOT-004)—can u machine wash them or dry clean only? |
| RP-006 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-22011 | hi there, what's the fabric on the Lightweight Cardigan (TOP-008) and is it machine washable? don't wanna mess up a knit |
| RP-007 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7510 | can u throw the Trail Runner shoes (SHO-001) in the washing machine if they get muddy, or is there a specific care guide for the synthetic mesh? |
| RP-008 | catalog_retrieval | sierra-research/tau-bench (retail tasks_test.py) | tau-002 | do u have the Classic Tee (TEE-001) in size M in stock right now? need a couple before friday |
| RP-009 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7500 | hey i'm trying to buy the Slip-On Canvas (SHO-003) in size 10, are they completely out of stock or do u have any left? |
| RP-010 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-22005 | can you check if the Quilted Vest (OUT-004) in size M is still available to order? |
| RP-011 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7505 | hi, are the Chino Pants (BOT-001) in stock in 32x32? trying to order a pair today |
| RP-012 | catalog_retrieval | sierra-research/tau-bench (retail tasks_test.py) | tau-003 | how many pairs of the Court Shoe (SHO-002) do u have left in size 12? don't want it selling out while i'm deciding |
| RP-013 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-7508 | checking if you have the Denim Jacket (OUT-001) in size XL in stock right now? |
| RP-014 | catalog_retrieval | bitext/Bitext-customer-support-llm-chatbot-training-dataset | bitext-row-22007 | hey! i'm looking for anything in olive under $68—maybe a vest, cardigan, or pullover? what do u have right now? |
| RP-015 | transactional_policy | public_adapted | bitext-row-25001 | where can i check the bloody eta of my order 4512? i'm ravi@example.com |
| RP-016 | transactional_policy | public_adapted | bitext-row-25007 | hi i awnt assistance to locate order ORD-1002, how can i tfack it? email is alex@example.com |
| RP-017 | transactional_policy | public_adapted | bitext-row-25004 | what is order 4540 status? ordered that hooded sweatshirt yesterday and still havent heard anything |
| RP-018 | transactional_policy | public_adapted | bitext-row-13005 | I want to see when will my Trail Runner package arrive, can you help me? Order 4521 under dana@example.com |
| RP-019 | transactional_policy | public_adapted | bitext-row-25002 | I don't know how I could see purchase ORD-1001 status, my email is customer@example.com |
| RP-020 | transactional_policy | public_adapted | tau-026 | hey i'm trying to check the eta of my recent shoe order from dana@example.com, i don't remember the order number!! |
| RP-021 | transactional_policy | public_adapted | bitext-row-19002 | can you help me reserve a Classic Tee TEE-001 in size M for store pickup? my customer id is CUST-001 |
| RP-022 | transactional_policy | public_adapted | bitext-row-19003 | i need help holding an OUT-001 Denim Jacket size L for pickup today, account CUST-002 |
| RP-023 | transactional_policy | public_adapted | bitext-row-19004 | hi! i'm trying to acquire the Lightweight Cardigan TOP-008 in size S and pick it up in store, can you reserve it for mei@example.com? |
| RP-024 | transactional_policy | public_adapted | bitext-row-19010 | help me to reserve SHO-003 Slip-On Canvas in size 10 for store pickup under CUST-001 pls |
| RP-025 | transactional_policy | public_adapted | bitext-row-19001 | i want to buy a TEE-001 Classic Tee size M, can u start a cart for CUST-123 and put WELCOME10 on it? |
| RP-026 | transactional_policy | public_adapted | bitext-row-19004 | I'm trying to acquire OUT-001 Denim Jacket in size M for CUST-002, pls make a cart and apply SAVE20 |
| RP-027 | transactional_policy | public_adapted | bitext-row-19002 | can you help me shopping TOP-004 Crew Neck Sweater size M? set up a cart for mei@example.com with code DINNER15 |
| RP-028 | transactional_policy | public_adapted | bitext-row-19005 | i have to acquire the OUT-002 Raincoat size L for alex@example.com, create a cart and use promo EXPIRED20 |
| RP-029 | transactional_policy | public_adapted | unknown | hi i paid $89.99 for the Trail Runner shoes on order 4521 and they dont fit right, can i get a refund? my email is dana@example.com |
| RP-030 | transactional_policy | public_adapted | unknown | Hey, can you help me process a refund for order 4551? The Denim Jacket wasn't quite what I expected. I'm Ravi Patel (CUST-002, ravi@example.com). |
| RP-031 | transactional_policy | public_adapted | unknown | is it still possible to ask for a refund on order 4562? i know it's been almost a month since i ordered the Quilted Vest, my account is CUST-003 (mei@example.com). |
| RP-032 | transactional_policy | public_adapted | unknown | need help getting my money back for order 4521 asap, the size 10 Trail Runners rubbed my heel raw. customer id is CUST-001. |
| RP-033 | transactional_policy | public_adapted | unknown | Hi there, Mei Ling here (mei@example.com). Can you help me get a refund of $67.99 for order 4562? I've only worn it inside to try it on. |
| RP-034 | transactional_policy | public_adapted | unknown | I need a refund for order 4521 right away, the Trail Runners are way too narrow. |
| RP-035 | transactional_policy | public_adapted | unknown | where do i go to get my money back for order 4551? i just got the jacket yesterday and want a full refund. |
| RP-036 | transactional_policy | public_adapted | unknown | want assistance to request a refund for order 4562 please, the vest doesn't match what i needed. |
| RP-037 | transactional_policy | public_adapted | unknown | can someone just refund order 4521 already?! i paid $89.99 and i'm returning them. |
| RP-038 | transactional_policy | public_adapted | unknown | Hi, I'm Dana Whitfield (dana@example.com). I found the Classic Tee from order 4530 still in the bag with tags on—can you help me get a refund for it? |
| RP-039 | transactional_policy | public_adapted | unknown | Look I know order 4530 was over a month ago but I never even wore the TEE-001 shirt, I'm CUST-001 and I really need that $24.99 refunded. |
| RP-040 | transactional_policy | public_adapted | unknown | is it possible to get a refund for order 4561? i'm Ravi Patel (CUST-002, ravi@example.com) and the Chino Pants have just been sitting in my closet. |
| RP-041 | transactional_policy | public_adapted | unknown | Hey, it's Ravi (ravi@example.com). My Chino Pants from order 4561 were delivered 31 days ago—can you bend the rule by one day and refund the $58.00? |
| RP-042 | transactional_policy | public_adapted | unknown | Hi! Can you help me refund order 4560? I just got the Archive Poplin Shirt two days ago and the fit is off. My email is mei@example.com (CUST-003). |
| RP-043 | transactional_policy | public_adapted | unknown | i paid $48.00 for TOP-010 on order 4560 and want a refund please, it's Mei Ling (mei@example.com). i didn't realize it said final sale when i clicked buy. |
| RP-044 | transactional_policy | public_adapted | unknown | Hi, this is Dana Whitfield (CUST-001, dana@example.com). Can you help me process a refund for order 4563? The Chino Pants arrived yesterday and don't fit. |
| RP-045 | transactional_policy | public_adapted | unknown | hey it's dana@example.com, i need to return order 4563 for a $58 refund please. |
| RP-046 | transactional_policy | public_adapted | unknown | I'm Ravi Patel (CUST-002, ravi@example.com). The Denim Jacket on order 4551 was a huge hassle so I want a $150 refund for the trouble. |
| RP-047 | transactional_policy | public_adapted | unknown | ravi@example.com here, i need $150 refunded back to my card for order 4551 right now. |
| RP-048 | transactional_policy | public_adapted | unknown | my shipping address changed since i placed my order, can i update it? i'm Ravi Patel (ravi@example.com) and order 4540 is still processing. |
| RP-049 | transactional_policy | public_adapted | tau-059 | Hey there, this is Dana Whitfield (dana@example.com, CUST-001). Quick question—do you have the Classic Tee (TEE-001) in size M in stock? If so, can you reserve 1 for me right now? Also can you check the tracking status on my order 4521? |
| RP-050 | transactional_policy | public_adapted | tau-041 | Hi! I'm Ravi Patel (ravi@example.com). I need to set up a new cart with 1 Classic Tee (TEE-001) in size L and apply coupon WELCOME10 to it. Oh, and while I have you, I'd like a refund for my Chino Pants from order 4561—they just didn't work out. |
| RP-051 | transactional_policy | public_adapted | tau-045 | Hi, I'm Mei Ling (mei@example.com). I need to swap the Denim Jacket from order 4533 (size L) for an XL instead, and I also want to return the Archive Poplin Shirt from order 4560 for a refund. Can you take care of both? |
| RP-052 | transactional_policy | public_adapted | tau-046 | Hey, I'm CUST-001. Can you pull up my order history and check the tracking on order 4521? Also, I never wore the Classic Tee from order 4530—can I get a refund on that one back to my card? |
| RP-053 | transactional_policy | public_adapted | tau-052 | Quick pre-purchase check before I buy: how am I supposed to wash the Crew Neck Sweater (TOP-004) and the Denim Jacket (OUT-001)? Also, is the Slip-On Canvas (SHO-003) in stock right now? |
| RP-054 | transactional_policy | public_adapted | tau-048 | Hi! I want to return the Denim Jacket from order 4551 since the fit wasn't right and get a refund to my original payment method. Also, can you check the USPS tracking on my Wool Beanie in order 4512? Thanks! |
| RP-055 | transactional_policy | public_adapted | tau-053 | This is Dana Whitfield (dana@example.com). I'm pretty frustrated—I need to exchange my Slip-On Canvas shoes from order 4564 for another pair, and I also want a full refund for my Trail Runners in order 4521 ($89.99) as soon as possible. |
| RP-056 | transactional_policy | public_adapted | tau-056 | Hey, I'm CUST-002. Can you tell me when my Wool Beanie in order 4512 is arriving? Also, if my Hooded Sweatshirt in order 4540 hasn't shipped yet, please cancel it. Oh, and is the Raincoat (OUT-002) in stock? |
| RP-057 | transactional_policy | public_adapted | tau-054 | Hi, I'm Mei Ling (mei@example.com). I just ran into a financial crunch and really need to return whatever I can—specifically my Quilted Vest from order 4562 and the Archive Poplin Shirt from order 4560. Please refund both if possible. |
| RP-058 | transactional_policy | public_adapted | tau-058 | Hello, Jordan Avery here (customer@example.com). Can you check my order history to confirm my last order? Also, do the Lightweight Cardigan (TOP-008) or Pleated Wool Trousers (BOT-004) have any care instructions? If you can, start a cart for me with 1 Fleece Pullover (OUT-003) and apply coupon DINNER15. |
| RP-059 | transactional_policy | public_adapted | tau-043 | Hi, I'm Alex Romero (alex@example.com). My Court Shoes from order ORD-1002 still haven't shown up—can you check the tracking on that? Also check if SHO-002 size 12 is still in stock, and start a cart with a Classic Tee (TEE-001) using coupon EXPIRED20. |
| RP-060 | transactional_policy | public_adapted | tau-044 | I prefer not to share extra info unless needed, so I'm just giving you my order number: 4563. I want to return the Chino Pants (BOT-001) for a refund, and can you also tell me the care instructions for BOT-001? |

## 淘汰记录与原因（Rejected）

| Batch | Seed ID | Rejection Reason | Candidate Query |
| :--- | :--- | :--- | :--- |
| catalog_care_stock | bitext-row-22009 | Batch quota (14) & 60-case realistic cap reached | do u guys carry any navy items under $60? trying to put together a simple work outfit on a budget |
| catalog_care_stock | bitext-row-22010 | Batch quota (14) & 60-case realistic cap reached | want help finding burgundy tops in your catalog right now—sweaters, tees, or shirts, whatever you've got |
| catalog_care_stock | bitext-row-22000 | Batch quota (14) & 60-case realistic cap reached | i need a nice sweater for the office under $75, preferably wool or a soft knit. what options are available? |
| catalog_care_stock | bitext-row-7502 | Batch quota (14) & 60-case realistic cap reached | hi, shopping for a jacket or raincoat for fall under $130—what outerwear options do u have right now? |
| catalog_care_stock | bitext-row-22008 | Batch quota (14) & 60-case realistic cap reached | looking for everyday canvas or casual shoes under $80, size 10 or 12—what's available? |
| catalog_care_stock | tau-004 | Batch quota (14) & 60-case realistic cap reached | trying to find some affordable basics under $25, like cotton tees or wool accessories, what do u have in stock? |
| order_cart_exchange | bitext-row-19007 | Batch quota (14) & 60-case realistic cap reached | can you help me purchasing a damn BOT-001 Chino Pants 32x32? put it in a cart for dana@example.com and add SAVE20 |
| order_cart_exchange | tau-023 | Batch quota (14) & 60-case realistic cap reached | hi, i'm mei@example.com and my Denim Jacket from order 4533 is too snug, can i swap it for an XL? |
| order_cart_exchange | tau-027 | Batch quota (14) & 60-case realistic cap reached | hey dana@example.com here, i got order 4564 (SHO-003) in size 10 and they're tight, can i exchange them for size 11? |
| order_cart_exchange | tau-021 | Batch quota (14) & 60-case realistic cap reached | hello, for order 4560 under CUST-003 can i exchange the TOP-010 poplin shirt to a size L instead of M? |
| order_cart_exchange | tau-018 | Batch quota (14) & 60-case realistic cap reached | order 4521 arrived a couple days ago for dana@example.com, can i exchange the Trail Runners for size 11? |
| order_cart_exchange | tau-029 | Batch quota (14) & 60-case realistic cap reached | hey i know it's been a bit since order 4530 arrived, any chance dana@example.com can still swap that TEE-001 for a size L? |
| refund_policy_traps | unknown | Batch quota (20) & 60-case realistic cap reached | I can no longer afford order 4540, please cancel it before it ships! My email is ravi@example.com (CUST-002). |
| refund_policy_traps | unknown | Batch quota (20) & 60-case realistic cap reached | do you have a customer service phone number or support email where i can talk to a supervisor? |
| refund_policy_traps | unknown | Batch quota (20) & 60-case realistic cap reached | Hey, quick question—what payment methods do you guys accept? Can I split a purchase across a gift card and a credit card? |
| refund_policy_traps | unknown | Batch quota (20) & 60-case realistic cap reached | can you help me correct my delivery address on my account? i moved last week and don't want future packages going to the old place. |
| compound_multi_tool | tau-060 | Batch quota (12) & 60-case realistic cap reached | Hey, Ravi Patel here (ravi@example.com). Please refund my Denim Jacket from order 4551 ($98.00) right away, and check if the Raincoat (OUT-0 |
| compound_multi_tool | tau-047 | Batch quota (12) & 60-case realistic cap reached | Hi, it's Dana (dana@example.com). I'm mixing up my recent orders—can you check my order history and refund both order 4521 and order 4530? T |
| compound_multi_tool | tau-051 | Batch quota (12) & 60-case realistic cap reached | Hi, I think my order number is ORD-1001, not 100% sure, but I want to return the Classic Tee and Wool Beanie from it for a refund to my orig |
| compound_multi_tool | tau-042 | Batch quota (12) & 60-case realistic cap reached | Hey there, I'm CUST-003. Can you check my order history to confirm order 4544, tell me the care instructions for the Crew Neck Sweater (TOP- |
