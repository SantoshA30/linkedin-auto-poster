---
content_type: topic
critic_model: gpt-4.1
draft_attempts: 1
draft_id: topic-2026-05-01-iac-best-practices
draft_model: gpt-4.1
generated_at: '2027-01-01T13:33:58.423002+00:00'
generation_time_s: 28.8
pattern: lessons
pillar: cloud-architecture
publish: false
scheduled_for: '2026-05-01'
topic_id: iac-best-practices
topic_title: Infrastructure as Code best practices I've learned
---

Saw a production resource change last month, and no one could trace who made the update. The Terraform scripts were floating around in a shared drive, no version history, no context. That confusion is avoidable. I always keep my IaC (Terraform, Bicep) in version control. Git tells me exactly who changed what, and why.

Hardcoded subnet IDs and storage account names? Been there. The first time I needed to spin up a new environment, I spent hours hunting down every environment-specific value. Now, I parameterize everything and keep secrets out of the codebase. Azure Key Vault and environment variables make this much easier.

I never merge without running terraform plan or Bicep what-if. Reading the plan output has saved me from accidental resource deletions more than once.

Untangling a broken state file or explaining resource drift to security is never fun. For me, skipping version control creates the most chaos, but hardcoded values quietly cause just as much trouble.

#CloudArchitecture #Terraform #InfrastructureAsCode #Azure #DevOps