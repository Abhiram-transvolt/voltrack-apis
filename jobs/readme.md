# `jobs/` – Data Job Service

This module handles the **fetching and processing of raw data** from various cloud sources (e.g., AWS Athena, S3, APIs). It serves as the core data ingestion layer of the system.

## 📁 Subfolders & Files

### `utils/`
Utility functions and scripts responsible for **fetching raw data** from various sources such as:
- APIs
- Amazon S3
- AWS Athena
- PostgreSQL databases

### `process_data/`
Contains logic for:
- **Cleaning** dirty or inconsistent data
- **Transforming** raw data into structured formats
- **Normalizing** datasets to fit internal schemas

### `daily_jobs/`
- **Processing Jobs** handling data for various use cases accordingly

### `main.py`
The **entry point** for running scheduled or manual jobs. It can be used to:
- Trigger data pipelines
- Schedule recurring fetch/process tasks

---

You can later integrate **Celery**, **cron**, or other scheduling systems here to automate data workflows._
