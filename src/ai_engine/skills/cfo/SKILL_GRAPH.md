# Skill Graph

Below is the dependency graph showing how CFO skills chain together for common workflows. Each arrow means "this skill feeds into" or "this skill is typically called after" the target skill.

## Full Dependency Map

```mermaid
flowchart TD
  TP["transaction-processing"]
  AP["accounts-payable-management"]
  AR["accounts-receivable-management"]
  PP["payroll-processing"]
  LM["ledger-management"]
  SM["subscription-management"]
  CM["cash-monitoring"]
  CF["cash-forecasting"]
  WCO["working-capital-optimization"]
  BR["bank-reconciliation"]
  BRM["banking-relationship-management"]
  DRM["data-room-management"]
  FF["fundraising-financials"]
  CT["cap-table-management"]
  IR["investor-relations"]
  FPM["fundraising-process-management"]
  TSA["term-sheet-analysis"]
  BCM["budget-creation-management"]
  RF["revenue-forecasting"]
  SCP["scenario-planning"]
  UEA["unit-economics-analysis"]
  BCM2["business-case-modeling"]
  FAT["forecast-accuracy-tracking"]
  MCP["monthly-close-process"]
  FSG["financial-statement-generation"]
  BOR["board-reporting"]
  AUP["audit-preparation"]
  TCM["tax-compliance-management"]
  ICD["internal-controls-design"]
  PSA["pricing-strategy-advisory"]
  PA["profitability-analysis"]
  SIM["strategic-initiative-modeling"]
  RM["risk-management"]
  CO["cost-optimization"]
  HCP["headcount-and-comp-planning"]

  TP --> LM
  AP --> LM
  AR --> LM
  PP --> LM
  SM --> LM
  BR --> CM
  TP --> BR
  LM --> FSG
  FSG --> BOR
  MCP --> FSG
  AP --> WCO
  AR --> WCO
  CM --> CF
  RF --> CF
  BCM --> CF
  AP --> CF
  AR --> CF
  WCO --> CF
  CF --> BRM
  FF --> CT
  FF --> DRM
  TSA --> CT
  FPM --> DRM
  FPM --> CT
  CT --> IR
  FSG --> IR
  CF --> IR
  BCM --> FAT
  RF --> FAT
  CF --> FAT
  BCM --> SCP
  RF --> SCP
  CF --> SCP
  UEA --> PSA
  UEA --> BCM2
  RF --> BCM2
  PA --> PSA
  PA --> SIM
  HCP --> BCM
  CO --> SM
  CO --> PA
  RM --> SIM
  AUP --> MCP
  TCM --> MCP
  ICD --> AUP
```

## Legend

- **Direction**: A → B means "A's output is used by B" or "A runs before B"
- **Tier 1 (Financial Ops)** converge into `ledger-management` and `bank-reconciliation`
- **Tier 2 (Cash & Treasury)** branches from operations data into forecasting
- **Tier 3 (Fundraising)** is a self-contained pipeline: data room → financials → cap table
- **Tier 4 (FP&A)** feeds from and into most other tiers
- **Tier 5 (Reporting)** is the final output tier — statements, board decks, compliance
- **Tier 6 (Strategic)** sits above all — advisory driven by unit economics and profitability

## Typical Chained Workflows

### Monthly Close Chain
`monthly-close-process` → `financial-statement-generation` → `board-reporting`

1. Run the close checklist (accruals, reconciliations, revenue recognition)
2. Generate P&L, balance sheet, cash flow statements
3. Build the board deck with variance commentary

### Fundraising Chain
`fundraising-financials` → `fundraising-process-management` → `data-room-management` → `cap-table-management` → `investor-relations`

1. Build the 3-statement financial model and valuation
2. Design the round structure and timeline
3. Prepare the data room for due diligence
4. Update the cap table and model dilution
5. Begin investor reporting cadence

### Annual Planning Chain
`revenue-forecasting` → `budget-creation-management` → `headcount-and-comp-planning` → `scenario-planning` → `cash-forecasting`

1. Build the revenue model (cohort, pipeline, or driver-based)
2. Set the top-down OpEx envelope and build department budgets
3. Model headcount hiring plan and comp costs
4. Run best/base/worst scenarios
5. Output cash forecast with runway implications

### Cost Optimization Chain
`cost-optimization` → `subscription-management` → `profitability-analysis`

1. Audit all vendor, tool, and operational costs
2. Analyze SaaS subscription usage and optimize tiers
3. Measure profitability impact per customer/segment

### Payroll Chain
`payroll-processing` → `tax-compliance-management` → `ledger-management`

1. Calculate gross-to-net, tax withholdings, benefits
2. File payroll taxes and compliance reports
3. Post journal entries to the general ledger

## Independent Skills

These skills can run on their own without being part of a chain:
- `pricing-strategy-advisory` (strategic, run when needed)
- `business-case-modeling` (one-off initiative analysis)
- `strategic-initiative-modeling` (M&A, expansion scenarios)
- `forecast-accuracy-tracking` (continuous monitoring)
- `internal-controls-design` (periodic implementation)
- `risk-management` (quarterly review)
- `banking-relationship-management` (annual negotiation cycle)
