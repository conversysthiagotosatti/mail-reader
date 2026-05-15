# Email Ticket Service

Serviço em Python que lê e-mails **não lidos** via **IMAP**, extrai assunto, corpo e remetente e marca a mensagem como **lida** após processar. Por padrão **não** chama API de chamados: os dados são expostos em **JSON** (painel web e log). Com `TICKET_API_ENABLED=true`, volta a enviar **POST** para a URL configurada (Softdesk, Conversys ou JSON genérico).

## Requisitos

- Python 3.11+
- Dependências: `requirements.txt`

## Configuração

1. Copie `.env` e preencha com credenciais reais (não commite segredos).
2. Veja **`configuration.example.env`** para dois cenários (só JSON vs. com API).

Variáveis principais:

| Variável | Descrição |
|----------|-----------|
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASS`, `EMAIL_FOLDER` | IMAP SSL |
| `TICKET_API_ENABLED` | `false` (padrão): ignora chamados HTTP; `true`: exige `API_URL` e `API_TOKEN` |
| `API_URL`, `API_TOKEN` | Obrigatórios só com `TICKET_API_ENABLED=true` (Bearer no POST) |
| `POLL_INTERVAL` | Intervalo entre ciclos de leitura (segundos, mínimo 5) |
| `TICKET_PROVIDER` | `generic` (padrão), `softdesk` ou `conversys` (formato do JSON da API) |
| `SENDERS_WHITELIST` | Opcional: e-mails permitidos, separados por vírgula |
| `SPAM_KEYWORDS` | Opcional: palavras que disparam descarte (marca como lido, não processa como chamado) |
| `DEDUP_ENABLED` | Anti-duplicidade por hash (padrão `true`) |

**JSON:** com a API desligada, cada e-mail válido gera um registro em `data/runtime_status.json` (`recent_emails`) e uma linha `Email (somente JSON, API desligada): {...}` em `logs/app.log`. O painel mostra o array formatado.

**Segurança:** senhas e tokens **não** são escritos em log. Ajuste `SENDERS_WHITELIST` em produção para restringir remetentes.

### Microsoft 365 / Outlook (`imap-mail.outlook.com`, `outlook.office365.com`)

Contas corporativas (ex.: `@telekom.com.br` no Exchange Online) costumam falhar com **LOGIN failed** porque a Microsoft **desliga ou restringe autenticação básica** no IMAP.

- Confirme **e-mail** e **senha** (ou **senha de aplicativo**, se o admin permitir e a conta tiver MFA).
- O **administrador do tenant** pode precisar: habilitar IMAP na caixa, permitir SMTP/IMAP autenticado, ou criar política que aceite “legacy” para esse uso.
- Se a organização exigir **somente OAuth2 / modern auth**, este projeto **não** implementa XOAUTH2 hoje — seria necessário outro fluxo (ex.: Graph API) ou um gateway que faça OAuth e exponha IMAP com credencial permitida.

`EMAIL_HOST` comum: `outlook.office365.com` ou `imap-mail.outlook.com` (porta **993** SSL).

### Painel web (configuração e monitoramento)

Há uma página HTML servida por Flask para editar parâmetros, ver o status da leitura, a lista **E-mails capturados (JSON)** e o final de `logs/app.log`.

1. Instale dependências (`flask` está no `requirements.txt`).
2. Em um terminal, na pasta `email_service`, execute o serviço de e-mail: `python run.py` (ou em segundo plano).
3. Em outro terminal: `python run_dashboard.py`.
4. Abra no navegador: **http://127.0.0.1:8765**

As alterações são gravadas em `data/settings.json` e passam a valer no **próximo ciclo** do worker (credenciais e URL são relidas a cada poll). Variáveis de caminho sensíveis (ex.: `DEDUP_FILE`) podem exigir **reiniciar** `run.py`.

No painel, a seção **Ciclo de leitura** grava `data/control.json`: você pode **desligar o automático** (para a integração no tempo até religar) e usar **Puxar e-mails agora** para um ciclo IMAP sob demanda — o worker `run.py` precisa estar rodando para honrar o pedido.

Variáveis de ambiente opcionais do painel: `DASHBOARD_HOST` (padrão `127.0.0.1`), `DASHBOARD_PORT` (padrão `8765`). Por padrão o painel só escuta em localhost; não exponha na internet sem autenticação reversa (proxy + login).

## Execução local

Na pasta `email_service`:

```bash
python -m venv venv
```

Linux/macOS:

```bash
source venv/bin/activate
```

Windows (PowerShell):

```powershell
.\venv\Scripts\Activate.ps1
```

Instalar e rodar:

```bash
pip install -r requirements.txt
python run.py
```

No Windows, se `python` não estiver no PATH, use `py -3 run.py`.

Logs em `logs/app.log`. Hashes de e-mails já processados em `data/processed_hashes.txt` (se dedup ativo).

## Testes

```bash
python -m unittest discover -s tests -v
```

Inclui funções mock em `app.parser.mock_parse_email_bytes` e `app.ticket_service.mock_create_ticket`.

## Extensões opcionais

- **IA / classificação:** edite `enrich_with_ai` em `app/utils.py` para preencher campos extras antes do POST.
- **Prioridade:** regras por palavras-chave em `app.parser.keyword_priority`.

## Produção — Linux (systemd)

1. Coloque o projeto em um caminho fixo, por exemplo `/opt/email_service`.
2. Crie o venv e instale dependências como acima.
3. Crie o unit file (ajuste usuário e caminhos):

```ini
[Unit]
Description=Email Ticket Service
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/opt/email_service
ExecStart=/opt/email_service/venv/bin/python run.py
Restart=always

[Install]
WantedBy=multi-user.target
```

4. Ativar:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now email_service.service
sudo journalctl -u email_service.service -f
```

## Produção — Windows

- **Agendador de Tarefas:** ação “Iniciar um programa”, programa `C:\caminho\email_service\venv\Scripts\python.exe`, argumentos `run.py`, iniciar em `C:\caminho\email_service`, “Executar com privilégios mais altos” apenas se necessário.
- **NSSM (Non-Sucking Service Manager):** instale o NSSM, crie um serviço apontando para `venv\Scripts\python.exe` com parâmetros `run.py` e diretório de trabalho `email_service`.

## Integração Softdesk / Conversys / SAP

- Use `TICKET_PROVIDER=softdesk` ou `conversys` para alterar o **formato do JSON** enviado (mapeamento de exemplo em `app/ticket_service.py`).
- APIs diferentes podem exigir outro esquema de autenticação; adapte headers em `create_ticket` conforme a documentação do fornecedor.

## Estrutura

```
email_service/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── email_reader.py
│   ├── parser.py
│   ├── ticket_service.py
│   ├── scheduler.py
│   ├── logger.py
│   └── utils.py
├── data/
├── logs/
├── templates/
│   └── dashboard.html
├── static/
├── tests/
├── requirements.txt
├── configuration.example.env
├── .env
├── run.py
├── run_dashboard.py
└── README.md
```
