import streamlit as st
import pandas as pd
from datetime import date

from data.contratos import (
    get_contratos_col, usuario_atual, tem_acesso, is_admin,
    TIPOS_SOLUCAO, MOEDAS, PERIODICIDADES, TIPOS_CONTATO,
    montar_item, validar_item, numero_existe, criar_contrato,
    enviar_arquivo_drive, nome_seguro, listar_account_managers, somar_meses, to_dt,
)


def _itens_vazios() -> pd.DataFrame:
    return pd.DataFrame([{
        "tipo": "Produto",
        "descricao": "",
        "fabricante": "",
        "moeda": "BRL",
        "valor_venda": 0.0,
        "margem_pct": 0.0,
        "periodicidade": "Anual",
        "inicio_faturamento": date.today(),
        "num_parcelas": 1,
    }])


def editor_itens(df: pd.DataFrame, key: str) -> pd.DataFrame:
    """data_editor padronizado para itens (usado também na página de consulta)."""
    return st.data_editor(
        df,
        key=key,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "tipo": st.column_config.SelectboxColumn("Tipo", options=TIPOS_SOLUCAO, required=True),
            "descricao": st.column_config.TextColumn("Solução (descrição)", required=True, width="large"),
            "fabricante": st.column_config.TextColumn("Fabricante"),
            "moeda": st.column_config.SelectboxColumn("Moeda", options=MOEDAS, required=True),
            "valor_venda": st.column_config.NumberColumn("Valor de venda", min_value=0.0, format="%.2f", required=True),
            "margem_pct": st.column_config.NumberColumn("Margem %", min_value=0.0, max_value=100.0, format="%.2f"),
            "periodicidade": st.column_config.SelectboxColumn("Faturamento", options=list(PERIODICIDADES), required=True),
            "inicio_faturamento": st.column_config.DateColumn("1º faturamento", format="DD/MM/YYYY", required=True),
            "num_parcelas": st.column_config.NumberColumn("Nº parcelas", min_value=1, step=1),
        },
    )


def _contato(prefixo: str, titulo: str) -> dict:
    st.markdown(f"**{titulo}**")
    c1, c2, c3 = st.columns(3)
    return {
        "nome": c1.text_input("Nome", key=f"{prefixo}_nome").strip(),
        "email": c2.text_input("E-mail", key=f"{prefixo}_email").strip().lower(),
        "telefone": c3.text_input("Telefone", key=f"{prefixo}_tel").strip(),
    }


def pagina_contratos_novo(db):
    if not tem_acesso():
        st.warning("Você não tem permissão para acessar esta aba.")
        return

    col = get_contratos_col(db)
    u = usuario_atual()

    st.markdown("<h2 style='text-align:center;'>📝 Novo Contrato</h2>", unsafe_allow_html=True)

    # O form é recriado com outra key após salvar, para limpar os campos
    form_ver = st.session_state.setdefault("contrato_form_ver", 0)

    with st.form(f"form_novo_contrato_{form_ver}"):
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

        # ---------------- Cliente ----------------
        st.subheader("Cliente")
        cliente_nome = st.text_input("Nome do cliente *").strip()
        contatos = {k: _contato(f"ct_{k}_{form_ver}", titulo) for k, titulo in TIPOS_CONTATO.items()}

        # ---------------- Itens ----------------
        st.subheader("Soluções (produtos e serviços)")
        st.caption(
            "Uma linha por solução. A margem é digitada em %; o valor da margem e o custo são calculados. "
            "As parcelas são geradas a partir do 1º faturamento e da periodicidade — dá para ajustar depois. "
            "Serviços que entrarem mais tarde podem ser incluídos na tela do contrato."
        )
        itens_df = editor_itens(_itens_vazios(), key=f"itens_novo_{form_ver}")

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
    if not cliente_nome:
        erros.append("Informe o nome do cliente.")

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

    st.session_state["contrato_form_ver"] = form_ver + 1
    st.session_state["contrato_flash"] = f"Contrato {numero} salvo com sucesso!"
    st.session_state["contrato_selecionado"] = str(novo_id)
    st.session_state["page"] = "contratos_consulta"
    st.rerun()
