"""
Camada de dados do módulo de Contratos.

Regras de acesso (aplicadas em TODAS as leituras e escritas):
- admin   -> vê e edita todos os contratos
- viewer  -> (líder comercial) vê todos; edita só os contratos em que é o account manager
- account -> (AM) vê e edita apenas os contratos em que é o account manager
- demais  -> sem acesso

Modelo do documento (coleção CenturyData.contratos):
{
  numero_contrato: str (único),
  status: "Ativo" | "Encerrado" | "Cancelado",
  cliente: {
      nome: str,
      contatos: {
          comercial:    {nome, email, telefone},
          compras:      {nome, email, telefone},
          contas_pagar: {nome, email, telefone},
      }
  },
  account_manager: {username, nome},
  data_fechamento: datetime,
  data_renovacao: datetime | None,          # próxima renovação
  anexos_contrato: [ {file_id, file_name, uploaded_at, uploaded_by} ],
  itens: [ {
      item_id, tipo ("Produto" | "Serviço"), descricao, fabricante,
      moeda ("BRL" | "USD"), valor_venda, margem_pct, margem_valor, custo,
      periodicidade, inicio_faturamento, num_parcelas,
      parcelas: [ {n, data, valor, status ("Pendente" | "Faturada" | "Paga")} ],
      invoices_fornecedor: [ {file_id, file_name, numero, valor, moeda, data, uploaded_at, uploaded_by} ],
      incluido_em, incluido_por,
  } ],
  renovacoes: [ {registrada_em, registrada_por, renovacao_anterior, nova_renovacao, observacao} ],
  observacoes: str,
  created_at, created_by, updated_at, updated_by
}
"""
import os
import re
import uuid
from datetime import date, datetime, timezone

import pandas as pd
import streamlit as st
from pymongo.collection import Collection

from utils.auxiliar import upload_to_drive

# ----------------------------------------------------------------
# Constantes
# ----------------------------------------------------------------
DB_NAME = "CenturyData"
COL_NAME = "contratos"

ROLES_COM_ACESSO = ("admin", "account", "viewer")
# perfis que podem ser donos de contrato e editam só os próprios
ROLES_AM = ("account", "viewer")
# perfis que enxergam os contratos de todos
ROLES_VEEM_TODOS = ("admin", "viewer")

TIPOS_SOLUCAO = ["Produto", "Serviço"]
MOEDAS = ["BRL", "USD"]
STATUS_CONTRATO = ["Ativo", "Encerrado", "Cancelado"]
STATUS_PARCELA = ["Pendente", "Faturada", "Paga"]

# periodicidade -> intervalo em meses entre parcelas (0 = parcela única)
PERIODICIDADES = {
    "Anual": 12,
    "Semestral": 6,
    "Trimestral": 3,
    "Mensal": 1,
    "Única": 0,
}

TIPOS_CONTATO = {
    "comercial": "Contato comercial",
    "compras": "Contato de compras",
    "contas_pagar": "Contato de contas a pagar",
}


# ----------------------------------------------------------------
# Conexão
# ----------------------------------------------------------------
def _client(db):
    """
    MongoClient a partir de uma Collection, Database ou do próprio client.
    Compara pelo nome da classe para aceitar também o mongomock (testes);
    não usar getattr genérico: no pymongo, db.qualquer_coisa vira uma coleção.
    """
    tipo = type(db).__name__
    if isinstance(db, Collection) or tipo == "Collection":
        return db.database.client
    if tipo == "Database":
        return db.client
    return db


def get_contratos_col(db) -> Collection:
    """Recebe o mesmo `db` que o app passa às páginas (coleção certificados)."""
    col = _client(db)[DB_NAME][COL_NAME]
    _garantir_indices(col)
    return col


_indices_criados = set()


def _garantir_indices(col: Collection):
    key = id(col.database.client)
    if key in _indices_criados:
        return
    col.create_index("numero_contrato", unique=True)
    col.create_index("account_manager.username")
    col.create_index("data_renovacao")
    _indices_criados.add(key)


# ----------------------------------------------------------------
# Sessão / permissão
# ----------------------------------------------------------------
def usuario_atual() -> dict:
    return {
        "username": (st.session_state.get("username") or "").lower(),
        "nome": st.session_state.get("nome") or "",
        "role": st.session_state.get("role") or "",
    }


def tem_acesso(role: str | None = None) -> bool:
    role = role if role is not None else usuario_atual()["role"]
    return role in ROLES_COM_ACESSO


def is_admin() -> bool:
    return usuario_atual()["role"] == "admin"


def ve_todos() -> bool:
    return usuario_atual()["role"] in ROLES_VEEM_TODOS


def filtro_escopo(escrita: bool = False) -> dict:
    """
    Filtro obrigatório em toda consulta.
    Leitura: admin e viewer -> {}, account -> só os dele.
    Escrita: admin -> {}, account e viewer -> só os dele.
    Qualquer outro perfil recebe um filtro que nunca casa.
    """
    u = usuario_atual()
    if u["role"] == "admin":
        return {}
    if not escrita and u["role"] in ROLES_VEEM_TODOS:
        return {}
    if u["role"] in ROLES_AM and u["username"]:
        return {"account_manager.username": u["username"]}
    return {"_id": {"$exists": False}}


def pode_editar(contrato: dict) -> bool:
    u = usuario_atual()
    if u["role"] == "admin":
        return True
    return u["role"] in ROLES_AM and contrato.get("account_manager", {}).get("username") == u["username"]


def _com_escopo(filtro: dict, escrita: bool = False) -> dict:
    escopo = filtro_escopo(escrita)
    if not escopo:
        return filtro
    return {"$and": [filtro, escopo]}


# ----------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------
def agora():
    return datetime.now(timezone.utc)


def to_dt(d) -> datetime | None:
    """date/str/Timestamp -> datetime (o Mongo não aceita `date`)."""
    if d is None or (isinstance(d, float) and pd.isna(d)):
        return None
    if isinstance(d, pd.Timestamp):
        if pd.isna(d):
            return None
        return d.to_pydatetime().replace(tzinfo=None)
    if isinstance(d, datetime):
        return d.replace(tzinfo=None)
    if isinstance(d, date):
        return datetime(d.year, d.month, d.day)
    if isinstance(d, str) and d.strip():
        ts = pd.to_datetime(d, errors="coerce", dayfirst=True)
        return None if pd.isna(ts) else ts.to_pydatetime().replace(tzinfo=None)
    return None


def to_date(d) -> date | None:
    dt = to_dt(d)
    return dt.date() if dt else None


def fmt_data(d) -> str:
    dt = to_dt(d)
    return dt.strftime("%d/%m/%Y") if dt else "—"


def fmt_moeda(valor, moeda: str) -> str:
    if valor is None or pd.isna(valor):
        return "—"
    simbolo = "R$" if moeda == "BRL" else "US$"
    s = f"{valor:,.2f}"
    if moeda == "BRL":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{simbolo} {s}"


def link_drive(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"


def somar_meses(d: datetime, meses: int) -> datetime:
    return (pd.Timestamp(d) + pd.DateOffset(months=meses)).to_pydatetime()


# ----------------------------------------------------------------
# Regras de negócio: margem e parcelas
# ----------------------------------------------------------------
def calcular_margem(valor_venda: float, margem_pct: float) -> tuple[float, float]:
    """Margem é digitada em %. Retorna (margem_valor, custo)."""
    valor_venda = float(valor_venda or 0)
    margem_pct = float(margem_pct or 0)
    margem_valor = round(valor_venda * margem_pct / 100, 2)
    custo = round(valor_venda - margem_valor, 2)
    return margem_valor, custo


def gerar_parcelas(valor_total: float, inicio, periodicidade: str, num_parcelas: int) -> list[dict]:
    """
    Divide o valor do item em parcelas a partir da data de início.
    A última parcela absorve a diferença de arredondamento.
    """
    inicio = to_dt(inicio)
    if inicio is None:
        return []
    intervalo = PERIODICIDADES.get(periodicidade, 12)
    n = 1 if intervalo == 0 else max(int(num_parcelas or 1), 1)
    valor_total = round(float(valor_total or 0), 2)
    base = round(valor_total / n, 2)

    parcelas = []
    for i in range(n):
        valor = base if i < n - 1 else round(valor_total - base * (n - 1), 2)
        parcelas.append({
            "n": i + 1,
            "data": somar_meses(inicio, intervalo * i),
            "valor": valor,
            "status": "Pendente",
        })
    return parcelas


def montar_item(dados: dict) -> dict:
    """Normaliza um item vindo do formulário/data_editor."""
    u = usuario_atual()
    moeda = dados.get("moeda") if dados.get("moeda") in MOEDAS else "BRL"
    valor = float(dados.get("valor_venda") or 0)
    pct = float(dados.get("margem_pct") or 0)
    margem_valor, custo = calcular_margem(valor, pct)
    periodicidade = dados.get("periodicidade") if dados.get("periodicidade") in PERIODICIDADES else "Anual"
    num_parcelas = 1 if PERIODICIDADES[periodicidade] == 0 else max(int(dados.get("num_parcelas") or 1), 1)
    inicio = to_dt(dados.get("inicio_faturamento"))

    return {
        "item_id": str(uuid.uuid4()),
        "tipo": dados.get("tipo") if dados.get("tipo") in TIPOS_SOLUCAO else "Produto",
        "descricao": (dados.get("descricao") or "").strip(),
        "fabricante": (dados.get("fabricante") or "").strip(),
        "moeda": moeda,
        "valor_venda": round(valor, 2),
        "margem_pct": round(pct, 2),
        "margem_valor": margem_valor,
        "custo": custo,
        "periodicidade": periodicidade,
        "inicio_faturamento": inicio,
        "num_parcelas": num_parcelas,
        "parcelas": gerar_parcelas(valor, inicio, periodicidade, num_parcelas),
        "invoices_fornecedor": [],
        "incluido_em": agora(),
        "incluido_por": u["username"],
    }


def validar_item(dados: dict) -> list[str]:
    erros = []
    if not (dados.get("descricao") or "").strip():
        erros.append("descrição da solução")
    try:
        if float(dados.get("valor_venda") or 0) <= 0:
            erros.append("valor maior que zero")
    except (TypeError, ValueError):
        erros.append("valor numérico")
    try:
        pct = float(dados.get("margem_pct") or 0)
        if pct < 0 or pct > 100:
            erros.append("margem entre 0 e 100%")
    except (TypeError, ValueError):
        erros.append("margem numérica")
    if to_dt(dados.get("inicio_faturamento")) is None:
        erros.append("início do faturamento")
    return erros


def totais_por_moeda(contrato: dict) -> dict:
    """{moeda: {venda, margem, custo}} — nunca soma BRL com USD."""
    tot = {}
    for it in contrato.get("itens", []):
        m = it.get("moeda", "BRL")
        t = tot.setdefault(m, {"venda": 0.0, "margem": 0.0, "custo": 0.0})
        t["venda"] += it.get("valor_venda") or 0
        t["margem"] += it.get("margem_valor") or 0
        t["custo"] += it.get("custo") or 0
    return tot


# ----------------------------------------------------------------
# Drive
# ----------------------------------------------------------------
def pasta_drive_contratos() -> str | None:
    try:
        return st.secrets["contratos"]["drive_folder_id"]
    except Exception:
        return None


def enviar_arquivo_drive(uploaded_file, prefixo: str) -> dict | None:
    """Sobe um st.file_uploader para o Drive e devolve o registro do anexo."""
    folder_id = pasta_drive_contratos()
    if not folder_id:
        st.error("Pasta do Drive para contratos não configurada (secrets: [contratos] drive_folder_id).")
        return None

    os.makedirs("temp", exist_ok=True)
    ext = os.path.splitext(uploaded_file.name)[1]
    file_path = os.path.join("temp", f"{uuid.uuid4()}{ext}")
    with open(file_path, "wb") as f:
        f.write(uploaded_file.getbuffer())

    custom_name = f"{prefixo}_{uuid.uuid4().hex[:8]}{ext}"
    try:
        file_id = upload_to_drive(custom_name, file_path, folder_id, custom_name)
    finally:
        try:
            os.remove(file_path)
        except OSError:
            pass

    if not file_id:
        return None
    return {
        "file_id": file_id,
        "file_name": custom_name,
        "nome_original": uploaded_file.name,
        "uploaded_at": agora(),
        "uploaded_by": usuario_atual()["username"],
    }


def nome_seguro(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in (s or "")).strip("_")[:60]


# ----------------------------------------------------------------
# CRUD (sempre com escopo)
# ----------------------------------------------------------------
def numero_existe(col: Collection, numero: str) -> bool:
    # verificação global (sem escopo): número de contrato é único na empresa
    return col.count_documents({"numero_contrato": numero.strip()}, limit=1) > 0


def criar_contrato(col: Collection, doc: dict):
    u = usuario_atual()
    if not tem_acesso(u["role"]):
        raise PermissionError("Sem permissão para cadastrar contratos.")
    # AM só pode cadastrar contrato em nome próprio
    if u["role"] != "admin":
        doc["account_manager"] = {"username": u["username"], "nome": u["nome"]}
    doc.setdefault("status", "Ativo")
    doc.setdefault("itens", [])
    doc.setdefault("renovacoes", [])
    doc.setdefault("anexos_contrato", [])
    doc["created_at"] = doc["updated_at"] = agora()
    doc["created_by"] = doc["updated_by"] = u["username"]
    return col.insert_one(doc).inserted_id


def listar_contratos(col: Collection, filtro: dict | None = None) -> list[dict]:
    return list(col.find(_com_escopo(filtro or {})).sort("data_fechamento", -1))


def obter_contrato(col: Collection, contrato_id):
    return col.find_one(_com_escopo({"_id": contrato_id}))


def atualizar_contrato(col: Collection, contrato_id, update: dict) -> bool:
    """`update` é um documento de update do Mongo ($set, $push, ...)."""
    u = usuario_atual()
    update = dict(update)
    update.setdefault("$set", {})
    update["$set"]["updated_at"] = agora()
    update["$set"]["updated_by"] = u["username"]
    # AM nunca pode transferir o contrato para outro AM
    if u["role"] != "admin":
        update["$set"].pop("account_manager", None)
    res = col.update_one(_com_escopo({"_id": contrato_id}, escrita=True), update)
    return res.matched_count > 0


def atualizar_item(col: Collection, contrato_id, item_id: str, campos: dict) -> bool:
    sets = {f"itens.$.{k}": v for k, v in campos.items()}
    u = usuario_atual()
    sets["updated_at"] = agora()
    sets["updated_by"] = u["username"]
    res = col.update_one(_com_escopo({"_id": contrato_id, "itens.item_id": item_id}, escrita=True), {"$set": sets})
    return res.matched_count > 0


def anexar_invoice(col: Collection, contrato_id, item_id: str, registro: dict) -> bool:
    u = usuario_atual()
    res = col.update_one(
        _com_escopo({"_id": contrato_id, "itens.item_id": item_id}, escrita=True),
        {
            "$push": {"itens.$.invoices_fornecedor": registro},
            "$set": {"updated_at": agora(), "updated_by": u["username"]},
        },
    )
    return res.matched_count > 0


def registrar_renovacao(col: Collection, contrato: dict, nova_data, observacao: str) -> bool:
    u = usuario_atual()
    registro = {
        "registrada_em": agora(),
        "registrada_por": u["username"],
        "renovacao_anterior": contrato.get("data_renovacao"),
        "nova_renovacao": to_dt(nova_data),
        "observacao": (observacao or "").strip(),
    }
    return atualizar_contrato(col, contrato["_id"], {
        "$set": {"data_renovacao": to_dt(nova_data)},
        "$push": {"renovacoes": registro},
    })


# ----------------------------------------------------------------
# Usuários
# ----------------------------------------------------------------
def listar_account_managers(db) -> list[dict]:
    """Usuários ativos que podem ser donos de contrato (account, viewer e admin)."""
    users = db["users"].find(
        {"role": {"$in": list(ROLES_COM_ACESSO)}, "ativo": {"$ne": False}},
        {"_id": 0, "username": 1, "nome": 1, "role": 1},
    )
    return sorted(
        [{"username": u["username"].lower(), "nome": u.get("nome") or u["username"]} for u in users if u.get("username")],
        key=lambda u: u["nome"],
    )


# ----------------------------------------------------------------
# Ferramentas (mesmo cadastro usado nos certificados)
# ----------------------------------------------------------------
def listar_ferramentas(db) -> list[str]:
    nomes = {(f.get("ferramenta") or "").strip() for f in db["ferramentas"].find({}, {"ferramenta": 1})}
    return sorted((n for n in nomes if n), key=str.lower)


# ----------------------------------------------------------------
# Clientes e contatos a partir da base de leads (sapinho.leads)
# ----------------------------------------------------------------
LEADS_DB, LEADS_COL = "sapinho", "leads"


def get_leads_col(db) -> Collection:
    return _client(db)[LEADS_DB][LEADS_COL]


def ultimo_valor(v):
    """Campos dos leads são listas onde o valor mais recente fica no fim."""
    if isinstance(v, list):
        vals = [x for x in v if x not in (None, "")]
        return vals[-1] if vals else None
    return v


def _txt(v) -> str:
    v = ultimo_valor(v)
    return "" if v is None else str(v).strip()


@st.cache_data(ttl=300, show_spinner="Carregando empresas dos leads...")
def listar_empresas_leads(_leads_col, cache_bust: int = 0) -> list[str]:
    """Empresas distintas (valor mais recente de cada lead), sem duplicar por maiúscula/minúscula."""
    vistas = {}
    for d in _leads_col.find({"empresa": {"$exists": True}}, {"empresa": 1}):
        nome = _txt(d.get("empresa"))
        if nome:
            vistas.setdefault(nome.lower(), nome)
    return sorted(vistas.values(), key=str.lower)


@st.cache_data(ttl=300, show_spinner=False)
def contatos_da_empresa(_leads_col, empresa: str, cache_bust: int = 0) -> list[dict]:
    """Leads cuja empresa mais recente é `empresa`."""
    if not empresa:
        return []
    rx = re.compile(f"^{re.escape(empresa.strip())}$", re.IGNORECASE)
    contatos = []
    proj = {"empresa": 1, "contato": 1, "email": 1, "celular": 1, "telefone": 1, "cargo": 1}
    for d in _leads_col.find({"empresa": rx}, proj):
        if _txt(d.get("empresa")).lower() != empresa.strip().lower():
            continue  # a empresa bate só num valor antigo do histórico
        contatos.append({
            "lead_id": str(d["_id"]),
            "nome": _txt(d.get("contato")),
            "email": _txt(d.get("email")).lower(),
            "telefone": _txt(d.get("celular")) or _txt(d.get("telefone")),
            "cargo": _txt(d.get("cargo")),
        })
    return sorted(contatos, key=lambda c: (c["nome"] or c["email"]).lower())
