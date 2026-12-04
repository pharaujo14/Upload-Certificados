import streamlit as st
import pandas as pd
from datetime import date

from data.contratos import (
    get_contratos_col, usuario_atual, tem_acesso, is_admin,
    TIPOS_SOLUCAO, MOEDAS, PERIODICIDADES, TIPOS_CONTATO,
    montar_item, validar_item, numero_existe, criar_contrato,
    enviar_arquivo_drive, nome_seguro, listar_account_managers, somar_meses, to_dt,
    listar_ferramentas, get_leads_col, listar_empresas_leads, contatos_da_empresa,
)

SELECIONE = "— selecione —"
CAMPOS_CONTATO = ("nome", "cargo", "email", "telefone")


# ================================================================
# Componentes reaproveitados pela página de consulta
# ================================================================
def editor_itens(df: pd.DataFrame, key: str, ferramentas: list[str]) -> pd.DataFrame:
    """data_editor padronizado para itens; fabricante vem do cadastro de ferramentas."""
    return st.data_editor(
        df,
        key=key,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "tipo": st.column_config.SelectboxColumn("Tipo", options=TIPOS_SOLUCAO, required=True),
            "descricao": st.column_config.TextColumn("Solução (descrição)", required=True, width="large"),
            "fabricante": st.column_config.SelectboxColumn("Fabricante / ferramenta", options=ferramentas),
            "moeda": st.column_config.SelectboxColumn("Moeda", options=MOEDAS, required=True),
            "valor_venda": st.column_config.NumberColumn("Valor de venda", min_value=0.0, format="%.2f", required=True),
            "margem_pct": st.column_config.NumberColumn("Margem %", min_value=0.0, max_value=100.0, format="%.2f"),
            "periodicidade": st.column_config.SelectboxColumn("Faturamento", options=list(PERIODICIDADES), required=True),
            "inicio_faturamento": st.column_config.DateColumn("1º faturamento", format="DD/MM/YYYY", required=True),
            "num_parcelas": st.column_config.NumberColumn("Nº parcelas", min_value=1, step=1),
        },
    )


def linha_item_vazia(tipo: str = "Produto") -> dict:
    return {
        "tipo": tipo, "descricao": "", "fabricante": None, "moeda": "BRL",
        "valor_venda": 0.0, "margem_pct": 0.0, "periodicidade": "Anual",
        "inicio_faturamento": date.today(), "num_parcelas": 1,
    }


def seletor_cliente(db, key: str, atual: str | None = None) -> str:
    """
    Cliente vem obrigatoriamente da base de leads. Fica FORA do form para que a
    troca de cliente recarregue os leads sugeridos nos contatos.
    `atual` (edição) é mantido na lista mesmo se não estiver mais nos leads.
    Retorna o nome do cliente ou "" se nada foi escolhido.
    """
    empresas = listar_empresas_leads(get_leads_col(db), st.session_state.get("leads_cache_bust", 0))
    opcoes = [SELECIONE] + empresas
    rotulos = {}
    idx = 0
    if atual:
        match = next((e for e in empresas if e.lower() == atual.lower()), None)
        if match is None:
            opcoes.append(atual)
            rotulos[atual] = f"{atual} (não está mais na base de leads)"
            match = atual
        idx = opcoes.index(match)

    c1, c2 = st.columns([5, 1])
    escolha = c1.selectbox("Cliente *", opcoes, index=idx, key=key, format_func=lambda x: rotulos.get(x, x),
                           help="Empresas da base de leads. Digite para filtrar. "
                                "Se o cliente não aparecer, cadastre-o primeiro em Leads › Fazer upload.")
    c2.write("")
    c2.write("")
    if c2.button("🔄", key=f"{key}_refresh", help="Recarregar lista de leads"):
        st.session_state["leads_cache_bust"] = st.session_state.get("leads_cache_bust", 0) + 1
        st.rerun()
    return "" if escolha == SELECIONE else escolha


SEM_LEAD = "— não puxar de lead —"


def _rotulos_leads(contatos_lead: list[dict]) -> dict:
    """rótulo exibido -> lead (rótulos únicos, sem depender de format_func)."""
    rot = {}
    for c in contatos_lead:
        base = f"{c['nome'] or '(sem nome)'} · {c['cargo'] or 'sem cargo'} · {c['email'] or 'sem e-mail'}"
        r, i = base, 2
        while r in rot:
            r, i = f"{base} ({i})", i + 1
        rot[r] = c
    return rot


def _preencher_com_lead(prefixo: str, rot: dict):
    """Callback do seletor: copia os dados do lead para os campos (que continuam editáveis)."""
    lead = rot.get(st.session_state.get(f"{prefixo}_lead"))
    if lead:
        for campo in CAMPOS_CONTATO:
            st.session_state[f"{prefixo}_{campo}"] = lead.get(campo, "")


def bloco_contatos(contatos_lead: list[dict], prefixo: str, atuais: dict | None = None) -> dict:
    """
    Renderiza os 3 contatos FORA do form e devolve {tipo: contato}.
    Os campos são livres; escolher um lead só preenche os campos.
    """
    atuais = atuais or {}
    rot = _rotulos_leads(contatos_lead)
    rotulo_por_id = {c["lead_id"]: r for r, c in rot.items()}
    if rot:
        st.caption(f"Os campos são livres. Se a pessoa estiver nos leads, escolha-a no seletor para preencher "
                   f"automaticamente ({len(rot)} lead(s) nesta empresa).")
    else:
        st.caption("Nenhum lead desta empresa na base — preencha os contatos manualmente.")

    resultado = {}
    for tipo, titulo in TIPOS_CONTATO.items():
        p = f"{prefixo}_{tipo}"
        atual = atuais.get(tipo, {})
        for campo in CAMPOS_CONTATO:
            st.session_state.setdefault(f"{p}_{campo}", atual.get(campo) or "")
        st.session_state.setdefault(f"{p}_lead", rotulo_por_id.get(atual.get("lead_id"), SEM_LEAD))

        st.markdown(f"**{titulo}**")
        if rot:
            st.selectbox("Puxar de um lead (opcional)", [SEM_LEAD] + list(rot), key=f"{p}_lead",
                         on_change=_preencher_com_lead, args=(p, rot))
        c1, c2, c3, c4 = st.columns(4)
        c1.text_input("Nome", key=f"{p}_nome")
        c2.text_input("Cargo", key=f"{p}_cargo")
        c3.text_input("E-mail", key=f"{p}_email")
        c4.text_input("Telefone", key=f"{p}_telefone")

        contato = {campo: (st.session_state.get(f"{p}_{campo}") or "").strip() for campo in CAMPOS_CONTATO}
        contato["email"] = contato["email"].lower()
        # mantém o vínculo com o lead só se o e-mail continua o do lead escolhido
        lead = rot.get(st.session_state.get(f"{p}_lead"))
        contato["lead_id"] = lead["lead_id"] if lead and lead["email"] == contato["email"] else None
        resultado[tipo] = contato
    return resultado


# ================================================================
# Página
# ================================================================
def pagina_contratos_novo(db):
    if not tem_acesso():
        st.warning("Você não tem permissão para acessar esta aba.")
        return

    col = get_contratos_col(db)
    u = usuario_atual()
    ferramentas = listar_ferramentas(db)
    leads_col = get_leads_col(db)

    st.markdown("<h2 style='text-align:center;'>📝 Novo Contrato</h2>", unsafe_allow_html=True)

    # A versão muda após salvar, recriando os widgets vazios
    ver = st.session_state.setdefault("contrato_form_ver", 0)

    # ---------------- Cliente (fora do form) ----------------
    st.subheader("Cliente")
    cliente_nome = seletor_cliente(db, key=f"novo_cliente_{ver}")
    if not cliente_nome:
        st.info("Escolha o cliente para continuar.")
        return
    contatos_lead = contatos_da_empresa(leads_col, cliente_nome, st.session_state.get("leads_cache_bust", 0))

    # ---------------- Contatos (fora do form: o seletor de lead preenche os campos) ----------------
    contatos = bloco_contatos(contatos_lead, prefixo=f"ct_{ver}_{nome_seguro(cliente_nome)}")

    with st.form(f"form_novo_contrato_{ver}"):
        # ---------------- Contrato ----------------
        st.subheader("Contrato")
        c1, c2, c3 = st.columns(3)
        numero = c1.text_input("Número do contrato *").strip()
        data_fechamento = c2.date_input("Data de fechamento *", value=date.today(), format="DD/MM/YYYY")
        data_renovacao = c3.date_input(
            "Data de renovação",
            value=somar_meses(to_dt(date.today()), 12).date(),
            format="DD/MM/YYYY",
        )

        if is_admin():
            ams = listar_account_managers(db)
            opcoes = [a["username"] for a in ams] or [u["username"]]
            nomes = {a["username"]: a["nome"] for a in ams}
            idx = opcoes.index(u["username"]) if u["username"] in opcoes else 0
            am_username = st.selectbox(
                "Account manager *", opcoes, index=idx,
                format_func=lambda x: f"{nomes.get(x, x)} ({x})",
            )
            account_manager = {"username": am_username, "nome": nomes.get(am_username, am_username)}
        else:
            st.caption(f"Account manager: **{u['nome']}**")
            account_manager = {"username": u["username"], "nome": u["nome"]}

        # ---------------- Itens ----------------
        st.subheader("Soluções (produtos e serviços)")
        st.caption(
            "Uma linha por solução. O fabricante vem do cadastro de ferramentas dos certificados. "
            "A margem é digitada em %; o valor da margem e o custo são calculados. "
            "As parcelas são geradas a partir do 1º faturamento e da periodicidade — dá para ajustar depois."
        )
        if not ferramentas:
            st.warning("Nenhuma ferramenta cadastrada em Certificados › Controle de Ferramentas.")
        itens_df = editor_itens(pd.DataFrame([linha_item_vazia()]), key=f"itens_novo_{ver}", ferramentas=ferramentas)

        # ---------------- Anexo e observações ----------------
        st.subheader("Anexos")
        anexo = st.file_uploader("Contrato assinado (PDF/imagem)", type=["pdf", "png", "jpg", "jpeg"])
        observacoes = st.text_area("Observações")

        salvar = st.form_submit_button("💾 Salvar contrato", type="primary")

    if not salvar:
        return

    # ---------------- Validação ----------------
    erros = []
    if not numero:
        erros.append("Informe o número do contrato.")
    elif numero_existe(col, numero):
        erros.append(f"Já existe um contrato com o número **{numero}**.")

    linhas = [r for r in itens_df.to_dict("records") if (r.get("descricao") or "").strip() or (r.get("valor_venda") or 0) > 0]
    if not linhas:
        erros.append("Inclua ao menos uma solução.")
    for i, r in enumerate(linhas, start=1):
        faltando = validar_item(r)
        if faltando:
            erros.append(f"Solução {i}: verifique " + ", ".join(faltando) + ".")

    if erros:
        for e in erros:
            st.error(e)
        return

    # ---------------- Gravação ----------------
    with st.spinner("Salvando contrato..."):
        anexos = []
        if anexo is not None:
            reg = enviar_arquivo_drive(anexo, f"contrato_{nome_seguro(numero)}_{nome_seguro(cliente_nome)}")
            if not reg:
                st.error("Falha ao enviar o anexo para o Google Drive. O contrato não foi salvo.")
                return
            anexos.append(reg)

        doc = {
            "numero_contrato": numero,
            "status": "Ativo",
            "cliente": {"nome": cliente_nome, "contatos": contatos},
            "account_manager": account_manager,
            "data_fechamento": to_dt(data_fechamento),
            "data_renovacao": to_dt(data_renovacao),
            "anexos_contrato": anexos,
            "itens": [montar_item(r) for r in linhas],
            "renovacoes": [],
            "observacoes": observacoes.strip(),
        }
        try:
            novo_id = criar_contrato(col, doc)
        except Exception as e:
            st.error(f"Erro ao salvar contrato: {e}")
            return

    st.session_state["contrato_form_ver"] = ver + 1
    st.session_state["contrato_flash"] = f"Contrato {numero} salvo com sucesso!"
    st.session_state["contrato_selecionado"] = str(novo_id)
    st.session_state["page"] = "contratos_consulta"
    st.rerun()
