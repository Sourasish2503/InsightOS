# Churn definition and risk bands
Churn means no purchase in the 90 days after a cutoff date. It is derived from
transactions; the dataset has no churn field. Risk bands come from the model:
High is probability 0.645 and above, Medium 0.323 to 0.645, Low below 0.323.
The model was tested on one window (cutoff 2011-09-10): precision 0.736, recall
0.810. A simple rule (no purchase in 90 days) scores 0.710 and 0.801, so the
model's gain is modest.
