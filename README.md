# PolicyMind — Role-Based HR Policy Assistant

PolicyMind is a Retrieval-Augmented Generation (RAG) based HR Policy Assistant that allows employees to ask questions about company HR policies using natural language.

The application retrieves relevant information from authorized HR policy PDF documents and uses a locally running Large Language Model (LLM) to generate answers based on the retrieved content.

It combines **FastAPI, MySQL, Sentence Transformers, NumPy, Ollama, and a Vanilla JavaScript frontend** to provide a role-based policy question-answering system.

> **Project status:** Backend APIs and core functionality are implemented. Some frontend features, including persistent chat-history integration and complete password-reset screens, are still pending.

---

## Table of Contents

1. [Project Overview](#project-overview)
2. [Key Features](#key-features)
3. [Technology Stack](#technology-stack)
4. [System Architecture](#system-architecture)
5. [How RAG Works](#how-rag-works)
6. [User Roles and Permissions](#user-roles-and-permissions)
7. [Project Structure](#project-structure)
8. [Requirements](#requirements)
9. [Installation and Setup](#installation-and-setup)
10. [Environment Configuration](#environment-configuration)
11. [Database Setup](#database-setup)
12. [Running the Application](#running-the-application)
13. [Using PolicyMind](#using-policymind)
14. [Document Management](#document-management)
15. [Policy Version Management](#policy-version-management)
16. [API Endpoints](#api-endpoints)
17. [Authentication and Security](#authentication-and-security)
18. [Running Tests](#running-tests)
19. [Known Limitations](#known-limitations)
20. [Future Improvements](#future-improvements)
21. [Contributing](#contributing)
22. [License](#license)

---

## 1. Project Overview

Organizations maintain different HR policies covering employee leave, attendance, payroll, compensation, workplace rules, and other internal procedures.

Employees may find it difficult to locate the correct information across multiple PDF documents.

PolicyMind addresses this problem by providing a centralized HR policy assistant.

Instead of manually searching through multiple PDF files, employees can ask questions and receive answers based on the policy documents they are authorized to access.

The application uses:

- PDF text extraction to process HR policy documents.
- Sentence Transformers to generate text embeddings.
- Semantic similarity search to retrieve relevant policy information.
- Ollama to run a local language model.
- FastAPI to provide backend APIs.
- MySQL to manage users, roles, documents, policy versions, chats, and audit records.

The application also supports role-based document access and historical policy retrieval.

---

## 2. Key Features

### AI-Powered HR Policy Assistant

- Ask HR-related questions using natural language.
- Retrieve relevant information from policy PDFs.
- Generate answers using a locally running LLM.
- Provide supporting source information for retrieved content.
- Return a fallback response when sufficient policy information is unavailable.

### Retrieval-Augmented Generation (RAG)

- Extract text from PDF documents.
- Split documents into smaller text chunks.
- Generate embeddings using Sentence Transformers.
- Perform semantic similarity search using NumPy.
- Retrieve relevant policy information before generating an answer.
- Filter documents according to user permissions.

### Role-Based Access Control

Three application roles:

- Admin
- HR
- Employee

Each role has different permissions for accessing and managing policy documents and application features.

### Document Management

- Upload HR policy PDF documents.
- Validate uploaded PDF files.
- Register existing policy documents.
- Manage document information.
- Download authorized documents.
- Archive and restore documents.
- Manage document-role permissions.
- Rebuild the RAG search index.

### Policy Version Management

- Maintain multiple versions of the same policy.
- Store policy version labels and effective dates.
- Automatically calculate policy version statuses.
- Identify active, scheduled, and superseded versions.
- Retrieve policy information based on a historical date.

### Authentication and Security

- JWT-based authentication.
- Argon2 password hashing.
- Password change functionality.
- Password-reset token generation and validation.
- User account activation and deactivation.
- Role-based authorization.
- Audit logging.

### Chat Management APIs

- Create chat sessions.
- Retrieve chat history.
- Rename chat sessions.
- Delete individual chat sessions.
- Delete all chat sessions belonging to a user.
- Export chat conversations as Markdown or JSON.

---

## 3. Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python 3.11+ |
| Backend Framework | FastAPI |
| API Server | Uvicorn |
| Database | MySQL |
| Database Connector | MySQL Connector/Python |
| Authentication | JWT, PyJWT |
| Password Security | Argon2, pwdlib |
| PDF Processing | PyMuPDF |
| Embedding Model | Sentence Transformers |
| Embedding Model Name | all-MiniLM-L6-v2 |
| Numerical Processing | NumPy |
| LLM Runtime | Ollama |
| Default LLM | Qwen 2.5 3B |
| Frontend | HTML5, CSS3, JavaScript |
| API Documentation | Swagger UI |
| Testing | Pytest, HTTPX |

---

## 4. System Architecture

```text
                   USER
                    |
                    v
          +---------------------+
          |    Web Frontend     |
          | HTML / CSS / JS     |
          +---------------------+
                    |
                    | HTTP Requests
                    v
          +---------------------+
          |     FastAPI         |
          |   Backend APIs      |
          +---------------------+
                    |
          +---------+----------+
          |                    |
          v                    v
  +---------------+    +-------------------+
  |    MySQL      |    |   RAG Pipeline    |
  |               |    |                   |
  | Users         |    | PDF Extraction    |
  | Roles         |    | Text Chunking     |
  | Documents     |    | Embeddings        |
  | Versions      |    | Semantic Search   |
  | Chats         |    | Permission Filter |
  | Audit Logs    |    |                   |
  +---------------+    +---------+---------+
                                 |
                                 v
                       +-------------------+
                       |      Ollama       |
                       |                   |
                       |   Qwen 2.5 3B     |
                       +-------------------+
                                 |
                                 v
                       +-------------------+
                       | Generated Answer  |
                       | and Source Details|
                       +-------------------+
```

### Main Backend Components

| File | Responsibility |
|---|---|
| `main.py` | FastAPI application, question-answering flow, and Ollama integration |
| `database.py` | MySQL database connections and transaction management |
| `auth.py` | Authentication and current-user verification |
| `auth_service.py` | User authentication and account-related operations |
| `security.py` | Password hashing and verification |
| `token_service.py` | Token-related security operations |
| `rag.py` | PDF text processing, chunking, embeddings, and semantic retrieval |
| `ingestion.py` | PDF validation, storage, document registration, and index refresh |
| `document_routes.py` | Document management API endpoints |
| `document_service.py` | Document-related database operations |
| `document_version_service.py` | Policy version and effective-date management |
| `user_routes.py` | Administrator user-management APIs |
| `user_service.py` | User account management operations |
| `password_routes.py` | Password change and reset APIs |
| `password_service.py` | Password validation and reset-token operations |
| `chat_routes.py` | Chat management API endpoints |
| `chat_service.py` | Persistent chat and message operations |
| `audit_service.py` | Application audit logging |

---

## 5. How RAG Works

PolicyMind uses Retrieval-Augmented Generation to answer questions from HR policy documents.

The RAG pipeline follows these steps:

### Step 1: PDF Document Upload

HR or Admin uploads an HR policy PDF.

The application validates the uploaded document and checks whether it is a readable PDF containing extractable text.

### Step 2: Text Extraction

PyMuPDF extracts text from the PDF pages.

### Step 3: Text Chunking

The extracted text is divided into smaller chunks.

Current configuration:

| Parameter | Value |
|---|---|
| Chunk Size | 1,000 characters |
| Chunk Overlap | 200 characters |

Chunking helps retrieve smaller and more relevant portions of policy documents.

### Step 4: Embedding Generation

The Sentence Transformers model converts text chunks into numerical vector representations.

Model:

`all-MiniLM-L6-v2`

These embeddings represent the semantic meaning of the text.

### Step 5: Semantic Search

When a user submits a question:

1. The question is converted into an embedding.
2. The application checks which documents the user's role can access.
3. It compares the question embedding with authorized document embeddings.
4. It ranks the most relevant text chunks.
5. The top relevant chunks are selected as context.

NumPy is used for similarity calculations.

### Step 6: LLM Answer Generation

The retrieved policy information and user question are sent to Ollama.

Default model:

`qwen2.5:3b`

The local language model generates an answer using the retrieved policy context.

### Step 7: Answer and Source Information

The application returns the generated answer and supporting source information where available.

If sufficient policy information cannot be retrieved, the application returns:

"I couldn't find sufficient information in the available policy documents to answer this question."

### RAG Configuration

| Component | Configuration |
|---|---|
| PDF Extraction | PyMuPDF |
| Chunking | 1,000 characters |
| Chunk Overlap | 200 characters |
| Embedding Model | all-MiniLM-L6-v2 |
| Similarity Search | NumPy |
| LLM Runtime | Ollama |
| Default LLM | Qwen 2.5 3B |

---

## 6. User Roles and Permissions

PolicyMind supports three roles.

### Admin

The Admin has the highest level of access.

Responsibilities:

- Manage user accounts.
- Create new users.
- Update user information.
- Assign user roles.
- Activate and deactivate accounts.
- Manage document permissions.
- Delete documents.
- Rebuild the RAG search index.
- Generate password-reset links for users.
- Access administrative document operations.

### HR

HR users manage HR policy documents.

Responsibilities:

- Upload policy PDFs.
- Register policy documents.
- View and manage documents.
- Archive and restore documents.
- Manage policy versions.
- Download permitted documents.
- Ask questions about authorized policies.

### Employee

Employees primarily use the AI assistant.

Responsibilities:

- Log in securely.
- Ask HR policy questions.
- Retrieve information from documents they are authorized to access.
- Download permitted policy documents.
- Manage their own chat sessions through the available APIs.
- Change their own password.

### Permission Overview

| Feature | Employee | HR | Admin |
|---|:---:|:---:|:---:|
| Ask policy questions | Yes | Yes | Yes |
| Download permitted PDFs | Yes | Yes | Yes |
| List documents | No | Yes | Yes |
| Upload policy PDFs | No | Yes | Yes |
| Archive documents | No | Yes | Yes |
| Restore documents | No | Yes | Yes |
| Manage policy versions | No | Yes | Yes |
| Delete documents | No | No | Yes |
| Manage document permissions | No | No | Yes |
| Rebuild search index | No | No | Yes |
| Manage users | No | No | Yes |
| Create password-reset links for users | No | No | Yes |

All authorization decisions are enforced by the backend.

---

## 7. Project Structure

```text
PolicyMind/
│
├── app/
│   ├── __init__.py
│   │
│   ├── main.py
│   ├── database.py
│   │
│   ├── auth.py
│   ├── auth_service.py
│   ├── security.py
│   ├── token_service.py
│   │
│   ├── user_routes.py
│   ├── user_service.py
│   │
│   ├── password_routes.py
│   ├── password_service.py
│   │
│   ├── document_routes.py
│   ├── document_service.py
│   ├── document_version_service.py
│   ├── ingestion.py
│   │
│   ├── chat_routes.py
│   ├── chat_service.py
│   ├── audit_service.py
│   │
│   ├── rag.py
│   │
│   ├── create_admin.py
│   ├── create_test_users.py
│   │
│   ├── schema.sql
│   │
│   └── migrations/
│       ├── 001_initial_schema.sql
│       └── 002_versions_chat_security.sql
│
├── frontend/
│   ├── index.html
│   ├── style.css
│   └── script.js
│
├── tests/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_auth.py
│   ├── test_security.py
│   ├── test_integration.py
│   ├── test_users.py
│   ├── test_chat.py
│   ├── test_documents.py
│   └── test_rag.py
│
├── data/
│   └── .gitkeep
│
├── .env.example
├── .gitignore
├── pytest.ini
├── requirements.txt
└── README.md
```

**Note:** The `data/` directory is used for local HR policy PDF storage. Do not upload confidential company policy documents or private employee information to a public repository.

---

## 8. Requirements

Before installing PolicyMind, make sure the following software is available.

| Software | Requirement |
|---|---|
| Python | 3.11 or newer |
| MySQL | MySQL 8 or compatible MariaDB |
| Ollama | Installed and running locally |
| Git | Required for repository cloning |
| Operating System | Windows, Linux, or macOS |

### Ollama Model

PolicyMind uses Ollama for local LLM inference.

Install Ollama and download the default model:

```bash
ollama pull qwen2.5:3b
```

Make sure Ollama is running before using the question-answering functionality.

---

## 9. Installation and Setup

### Step 1: Clone the Repository

```bash
git clone https://github.com/YOUR-USERNAME/PolicyMind.git
```

Navigate to the project:

```bash
cd PolicyMind
```

Replace `YOUR-USERNAME` with your actual GitHub username.

### Step 2: Create a Virtual Environment

Windows PowerShell:

```powershell
python -m venv .venv
```

Activate it:

```powershell
.venv\Scripts\Activate.ps1
```

Windows Command Prompt:

```bat
.venv\Scripts\activate
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Step 3: Install Dependencies

Upgrade pip:

```bash
python -m pip install --upgrade pip
```

Install project dependencies:

```bash
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables

Copy the example environment file.

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Linux / macOS:

```bash
cp .env.example .env
```

Open `.env` and configure the database credentials and JWT secret.

### Step 5: Configure Ollama

Download the model:

```bash
ollama pull qwen2.5:3b
```

### Step 6: Create the Database

Create the MySQL database and apply the SQL migrations.

See the [Database Setup](#12-database-setup) section.

### Step 7: Create the Admin Account

Run:

```bash
python -m app.create_admin
```

Follow the prompts to create the first administrator account.

### Step 8: Start the Application

```bash
uvicorn app.main:app --reload
```

Open the application in your browser:

`http://127.0.0.1:8000`

---

## 10. Environment Configuration

PolicyMind uses environment variables to manage database connections, authentication, PDF storage, Ollama, and password-reset settings.

The project includes an `.env.example` file.

| Variable | Description | Example |
|---|---|---|
| `DB_HOST` | MySQL server hostname | `localhost` |
| `DB_PORT` | MySQL port | `3306` |
| `DB_USER` | MySQL username | `root` |
| `DB_PASSWORD` | MySQL password | Your database password |
| `DB_NAME` | Application database name | `policymind_db` |
| `JWT_SECRET` | Secret used for JWT signing | Random secure value |
| `POLICY_DATA_DIR` | Policy PDF storage directory | Optional |
| `MAX_UPLOAD_MB` | Maximum PDF upload size in MB | `20` |
| `MAX_PDF_PAGES` | Maximum PDF page count | `300` |
| `OLLAMA_URL` | Ollama generation endpoint | `http://127.0.0.1:11434/api/generate` |
| `OLLAMA_MODEL` | Local LLM model | `qwen2.5:3b` |
| `OLLAMA_TIMEOUT` | LLM request timeout in seconds | `180` |
| `APP_BASE_URL` | Application URL used in reset links | `http://127.0.0.1:8000` |
| `RESET_TOKEN_MINUTES` | Reset token validity | `30` |
| `RESET_MAX_PER_HOUR` | Password-reset request limit | `3` |
| `RESET_LOG_LINK` | Development reset-link logging | `false` |
| `SMTP_HOST` | SMTP server hostname | Optional |
| `SMTP_PORT` | SMTP server port | `587` |
| `SMTP_USER` | SMTP username | Optional |
| `SMTP_PASSWORD` | SMTP password | Optional |
| `SMTP_FROM` | Sender email address | Optional |
| `SMTP_USE_SSL` | SMTP SSL setting | `false` |
| `TEST_DB_NAME` | Automated test database | `policymind_test` |

Generate a secure JWT secret:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Copy the generated value into your `.env` file.

**Important:** Never upload your actual `.env` file, database password, or JWT secret to GitHub.

---

## 11. Database Setup

PolicyMind uses MySQL to store application data.

### Create the Database

Open MySQL and execute:

```sql
CREATE DATABASE IF NOT EXISTS policymind_db
CHARACTER SET utf8mb4
COLLATE utf8mb4_unicode_ci;
```

Alternatively, run:

```bash
mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS policymind_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
```

### Apply Database Migrations

Run the migrations in the following order from the project root.

First migration:

```bash
mysql -u root -p policymind_db < app/migrations/001_initial_schema.sql
```

Second migration:

```bash
mysql -u root -p policymind_db < app/migrations/002_versions_chat_security.sql
```

These migrations create and update the database schema required by PolicyMind.

If you already have a database created using the first migration, review its current schema and apply only the migration that has not yet been applied.

Always back up an existing database before applying schema changes.

### Create the Administrator

After database setup, execute:

```bash
python -m app.create_admin
```

The script prompts for the administrator's details.

For development purposes, you can also create sample users:

```bash
python -m app.create_test_users
```

Use sample accounts only in a development environment.

---

## 12. Running the Application

Make sure:

- The Python virtual environment is activated.
- MySQL is running.
- Database migrations are applied.
- `.env` is configured.
- The Ollama model is installed.

Start FastAPI:

```bash
uvicorn app.main:app --reload
```

### Application URLs

| Resource | URL |
|---|---|
| PolicyMind Web Application | http://127.0.0.1:8000 |
| Swagger API Documentation | http://127.0.0.1:8000/docs |
| Health Check | http://127.0.0.1:8000/health |

The health endpoint should return:

```json
{
  "status": "healthy"
}
```

The `--reload` option is intended for local development, not production deployment.

---

## 13. Using PolicyMind

### Login

1. Open the PolicyMind application.
2. Enter your registered email address and password.
3. The backend validates the credentials.
4. A JWT access token is returned after successful authentication.
5. The authenticated user's information is loaded.

### Ask a Policy Question

1. Open the chat interface.
2. Enter an HR-related question.
3. Submit the question.
4. The backend verifies the user's authentication.
5. The RAG pipeline checks the user's document permissions.
6. Relevant policy information is retrieved.
7. Ollama generates an answer using the retrieved context.
8. The application displays the answer and available source information.

### Example Questions

```text
How many days of annual leave are provided?

What is the work-from-home policy?

What is the employee leave application process?

What are the rules for employee attendance?

What does the policy say about employee onboarding?
```

Answers depend on the policy documents uploaded to the application and the permissions assigned to the user's role.

---

## 14. Document Management

PolicyMind provides APIs for managing HR policy documents.

### Upload Policy Documents

HR and Admin users can upload PDF policy documents.

The upload process validates:

- PDF file format.
- PDF file readability.
- Password protection.
- Extractable text availability.
- Maximum upload size.
- Maximum number of pages.

Default limits:

| Setting | Default |
|---|---|
| Maximum File Size | 20 MB |
| Maximum PDF Pages | 300 |

The application generates its own storage filename instead of trusting the original filename.

### Document Operations

- Upload a policy document.
- Register an existing document.
- View document information.
- Download authorized documents.
- Archive a document.
- Restore an archived document.
- Manage document permissions.
- Delete documents (Admin only).
- Rebuild the search index (Admin only).

### PDF Processing Limitation

The current PDF ingestion implementation requires extractable text.

Scanned or image-only PDFs are not supported because OCR functionality has not been implemented.

---

## 15. Policy Version Management

PolicyMind supports multiple versions of the same HR policy.

For example:

| Policy | Version | Effective From |
|---|---|---|
| Leave Policy | V1 | 2025-04-01 |
| Leave Policy | V2 | 2026-01-01 |
| Leave Policy | V3 | 2026-10-01 |

The version management service calculates the policy status based on effective dates.

Available statuses:

- **Active** — the version currently in force.
- **Scheduled** — a future version that has not yet become effective.
- **Superseded** — an older version replaced by a newer effective version.
- **Archived** — a version excluded from normal active policy retrieval.

### Historical Policy Retrieval

The `/ask` endpoint supports an optional `as_of_date` parameter.

This allows the application to retrieve policy versions that were in force on a specified date.

For example:

```json
{
  "question": "How many annual leave days are provided?",
  "as_of_date": "2025-06-01"
}
```

This is useful when employees or HR administrators need information about an older policy period.

---

## 16. API Endpoints

PolicyMind provides REST APIs through FastAPI.

The complete request and response schemas are available through Swagger UI:

`http://127.0.0.1:8000/docs`

### Authentication APIs

| Method | Endpoint | Description |
|---|---|---|
| POST | `/auth/login` | User login |
| GET | `/auth/me` | Retrieve current user information |
| POST | `/auth/change-password` | Change current password |
| POST | `/auth/forgot-password` | Request password reset |
| POST | `/auth/reset-password` | Reset password using a valid token |

### AI Question-Answering APIs

| Method | Endpoint | Description |
|---|---|---|
| POST | `/ask` | Ask questions using authorized HR policy documents |
| POST | `/generate` | Generate a response from a raw prompt (Admin only) |

### Document Management APIs

| Method | Endpoint | Description |
|---|---|---|
| GET | `/documents` | List documents |
| POST | `/documents` | Register an existing document |
| POST | `/documents/upload` | Upload a PDF policy |
| GET | `/documents/versions` | List policy versions |
| POST | `/documents/reindex` | Rebuild the RAG search index |
| GET | `/documents/{document_id}` | Retrieve document information |
| GET | `/documents/{document_id}/file` | Download a permitted document |
| PATCH | `/documents/{document_id}/archive` | Archive a document |
| PATCH | `/documents/{document_id}/activate` | Restore or activate a document |
| PUT | `/documents/{document_id}/version` | Update policy version metadata |
| GET | `/documents/{document_id}/permissions` | Retrieve document permissions |
| PUT | `/documents/{document_id}/permissions` | Update document permissions |
| DELETE | `/documents/{document_id}` | Delete a document |

### User Management APIs

| Method | Endpoint | Description |
|---|---|---|
| GET | `/users` | List users |
| POST | `/users` | Create a user |
| GET | `/users/{user_id}` | Retrieve user details |
| PUT | `/users/{user_id}` | Update user information |
| PATCH | `/users/{user_id}/role` | Change user role |
| PATCH | `/users/{user_id}/activate` | Activate a user |
| PATCH | `/users/{user_id}/deactivate` | Deactivate a user |
| POST | `/users/{user_id}/password-reset-link` | Generate a password-reset link |

All user-management endpoints require Admin authorization.

### Chat Management APIs

| Method | Endpoint | Description |
|---|---|---|
| GET | `/chats` | List current user's chat sessions |
| POST | `/chats` | Create a new chat |
| GET | `/chats/{session_id}` | Retrieve a chat and its messages |
| PATCH | `/chats/{session_id}` | Rename a chat |
| DELETE | `/chats/{session_id}` | Delete a chat |
| DELETE | `/chats` | Delete all chats belonging to the current user |
| GET | `/chats/{session_id}/export` | Export chat as Markdown or JSON |

Chat APIs restrict users to their own chat sessions.

---

## 17. Authentication and Security

PolicyMind implements several security mechanisms.

### JWT Authentication

The application uses JSON Web Tokens for authenticated API access.

Protected endpoints require a valid bearer token.

### Password Hashing

Passwords are hashed using Argon2 through `pwdlib`.

Plain-text passwords are not stored in the database.

### Role-Based Authorization

The backend verifies user roles before allowing access to protected operations.

### Password Reset

The password-reset workflow supports:

- Reset-token generation.
- Token expiration.
- Single-use reset tokens.
- SHA-256 hashed token storage.
- Password validation.
- Request rate limiting.

The current password validation requires:

- 12–128 characters.
- At least one letter.
- At least one digit.
- Checks against common passwords and user-identifying values.

### Audit Logging

Security-relevant operations are recorded through the audit service.

### Important Security Practices

- Never commit `.env` files.
- Never publish database passwords or JWT secrets.
- Do not upload confidential company policies to a public repository.
- Use HTTPS before exposing the application beyond a trusted local environment.
- Use separate credentials for development, testing, and production.
- Review user permissions before granting access to policy documents.
- Disable development-only reset-link logging outside local development.

PolicyMind should undergo a security review before being used with real employee information or deployed in a production organization.

---

## 18. Running Tests

PolicyMind includes automated tests for:

- Authentication.
- Password security.
- User management.
- Document management.
- Chat functionality.
- RAG retrieval.
- Integration workflows.

Testing uses:

- Pytest.
- FastAPI TestClient.
- HTTPX.
- A dedicated MySQL test database.
- Fake embedding and LLM implementations.

### Test Database Safety

The default test database is:

`policymind_test`

The test configuration requires the database name to end with `_test`.

The test fixture creates and drops this database during the test session. It also clears test data between tests.

**Never configure `TEST_DB_NAME` to point to your development or production database.**

The MySQL account used for testing must have permission to create and drop databases.

### Execute Tests

Run:

```bash
python -m pytest
```

The tests use fake embedding and LLM implementations, so a running Ollama server and downloading the real embedding model are not required for the test suite.

---

## 19. Known Limitations

The following limitations apply to the current implementation:

1. **Frontend chat persistence:** The backend supports persistent chat sessions, but the current frontend manages its visible chat list in browser memory. It is not yet integrated with the `/chats` APIs, and the frontend does not currently send a `session_id` with `/ask`.

2. **Password-reset interface:** Backend password-reset APIs are available, but the frontend does not yet include a complete reset screen that reads and processes the reset-token URL parameter.

3. **Administrative interface:** Several user-management and document-management operations are available through backend APIs, but the frontend does not yet provide a complete interface for every operation.

4. **Scanned PDF support:** OCR is not implemented. The application requires PDFs containing extractable text.

5. **In-memory search index:** The current RAG implementation stores embeddings and searchable chunks in application memory. It does not use a dedicated persistent vector database.

6. **Local LLM dependency:** Live answer generation requires Ollama and the configured model to be available.

These limitations should be considered before using the application in a production environment.

---

## 20. Future Improvements

Potential improvements include:

- Integrating the frontend with persistent chat APIs.
- Developing complete Admin and HR dashboards.
- Adding a complete password-reset frontend.
- Implementing OCR for scanned PDF documents.
- Evaluating a persistent vector database for larger policy collections.
- Improving retrieval quality and answer evaluation.
- Adding automated CI workflows.
- Adding production deployment configuration.
- Improving monitoring and application logging.
- Performing additional security testing.

---

## 21. Contributing

Contributions and suggestions are welcome.

To contribute:

1. Fork the repository.
2. Create a new feature branch.
3. Implement your changes.
4. Add or update relevant tests.
5. Run the test suite.
6. Submit a pull request with a clear description.

Please do not include credentials, confidential documents, or personal employee information in commits or pull requests.

---

## 22. License

No license file was included with this project.

A license should be added only after selecting one that you have the right to apply to this codebase.

Until a license is added, assume that the project is not licensed for reuse, modification, or redistribution by others.

---

## Author

**Aishwarya H.**

GitHub: https://github.com/aishwaryahariharan0/Policy-Mind

---

**PolicyMind — Making HR Policy Information Easier to Access Through AI.**
