# Expense Report Submission

## Summary
Employees need a way to submit expense reports for reimbursement. A report
contains one or more receipts, each with an amount, category, and date.
Reports go through manager approval before payout.

## Acceptance Criteria
- Employee can create a draft report and add receipts to it
- Each receipt must have amount, category (Travel, Meals, Lodging, Other),
  and a date no older than 90 days
- Employee can submit a draft for approval only if it has ≥1 receipt and the
  total is > $0
- On submission, the report's direct manager receives an email notification
- Manager can approve, reject (with comment), or request changes
- An approved report enters the "Awaiting Payout" state and triggers payroll
- A rejected report returns to "Draft" with the manager comment visible
- Employees can view the status of all their reports
- Reports older than 1 year are archived (read-only)
