import streamlit as st
import pandas as pd
from datetime import date, timedelta
from bson import ObjectId

from data.contratos import (
    get_contratos_col, tem_acesso, ve_todos, pode_editar, usuario_atual, STATUS_PARCELA,
    listar_contratos, obter_contrato, atualizar_item, fmt_moeda, to_dt, to_date,
)


def _abrir(contrato_id: str):
    st.session_state["contrato_selecionado"] = contrato_id
    st.session_state["page"] = "contratos_consulta"
    st.rerun()


def _renovacoes(contratos: list[dict]):
    st.subheader("🔁 Renovações")
    janela = st.select_slider("Mostrar renovações nos próximos", options=[30, 60, 90, 180, 365], value=90,
                              format_func=lambda d: f"{d} dias")
    hoje = date.today()
    limite = hoje + timedelta(days=janela)

    linhas = []
    for c in contratos:
        if c.get("status") != "Ativo":
            continue
        d = to_date(c.get("data_renovacao"))
        if d and d <= limite:
            linhas.append({
                "_id": str(c["_id"]),
                "Dias": (d - hoje).days,
                "Renovação": d,
                "Número": c.get("numero_contrato"),
                "Cliente": c.get("cliente", {}).get("nome"),
                "AM": c.get("account_manager", {}).get("nome"),
            })

    if not linhas:
        st.success("Nenhuma renovação no período.")
        return

    df = pd.DataFrame(linhas).sort_values("Dias")
    vencidas = int((df["Dias"] < 0).sum())
    k1, k2 = st.columns(2)
    k1.metric("Renovações no período", len(df))
    k2.metric("Vencidas sem renovação registrada", vencidas)

    st.dataframe(
        df.drop(columns=["_id"]).style.apply(
            lambda r: ["background-color:#f8d7da" if r["Dias"] < 0 else
                       "background-color:#fff3cd" if r["Dias"] <= 30 else ""] * len(r), axis=1),
        use_container_width=True, hide_index=True,
        column_config={"Renovação": st.column_config.DateColumn(format="DD/MM/YYYY")},
    )

    rot = {r["_id"]: f"{r['Número']} — {r['Cliente']}" for r in linhas}
    c1, c2 = st.columns([4, 1])
    sel = c1.selectbox("Abrir contrato", list(rot), format_func=rot.get, key="agenda_renov_sel")
    c2.write("")
    c2.write("")
    if c2.button("Abrir", key="agenda_renov_btn", use_container_width=True):
        _abrir(sel)


def _faturamento(col, contratos: list[dict]):
    st.subheader("💰 Faturamento")
    hoje = date.today()
    c1, c2, c3 = st.columns([1, 1, 2])
    ano = c1.number_input("Ano", min_value=2020, max_value=2100, value=hoje.year, step=1)
    mes = c2.selectbox("Mês", list(range(1, 13)), index=hoje.month - 1,
                       format_func=lambda m: ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"][m - 1])
    incluir_atrasadas = c3.checkbox("Incluir parcelas pendentes de meses anteriores", value=True)

    inicio = date(int(ano), int(mes), 1)
    fim = (pd.Timestamp(inicio) + pd.offsets.MonthEnd(0)).date()

    linhas = []
    for c in contratos:
        if c.get("status") == "Cancelado":
            continue
        for it in c.get("itens", []):
            for p in it.get("parcelas", []):
                d = to_date(p.get("data"))
                if not d:
                    continue
                no_mes = inicio <= d <= fim
                atrasada = d < inicio and p.get("status") == "Pendente"
                if no_mes or (incluir_atrasadas and atrasada):
                    linhas.append({
                        "_cid": str(c["_id"]), "_item": it["item_id"], "_n": p.get("n"),
                        "_edit": pode_editar(c),
                        "Data": d,
                        "Contrato": c.get("numero_contrato"),
                        "Cliente": c.get("cliente", {}).get("nome"),
                        "AM": c.get("account_manager", {}).get("nome"),
                        "Solução": it.get("descricao"),
                        "Moeda": it.get("moeda"),
                        "Valor": p.get("valor"),
                        "Status": p.get("status", "Pendente"),
                    })

    if not linhas:
        st.info("Nenhuma parcela no período.")
        return

    df = pd.DataFrame(linhas).sort_values(["Data", "Contrato"]).reset_index(drop=True)

    cols = st.columns(4)
    i = 0
    for moeda in sorted(df["Moeda"].dropna().unique()):
        dm = df[df["Moeda"] == moeda]
        cols[i % 4].metric(f"A faturar {moeda}", fmt_moeda(dm[dm["Status"] == "Pendente"]["Valor"].sum(), moeda))
        cols[(i + 1) % 4].metric(f"Faturado/pago {moeda}", fmt_moeda(dm[dm["Status"] != "Pendente"]["Valor"].sum(), moeda))
        i += 2

    if ve_todos() and usuario_atual()["role"] != "admin":
        st.caption("Altere o status direto na tabela e clique em salvar. "
                   "Você só consegue alterar parcelas dos seus contratos.")
    else:
        st.caption("Altere o status direto na tabela e clique em salvar.")
    visiveis = ["Data", "Contrato", "Cliente", "AM", "Solução", "Moeda", "Valor", "Status"]
    if not ve_todos():
        visiveis.remove("AM")
    with st.form("agenda_fat"):
        ed = st.data_editor(
            df[visiveis], hide_index=True, use_container_width=True,
            disabled=[c for c in visiveis if c != "Status"],
            column_config={
                "Data": st.column_config.DateColumn(format="DD/MM/YYYY"),
                "Valor": st.column_config.NumberColumn(format="%.2f"),
                "Status": st.column_config.SelectboxColumn(options=STATUS_PARCELA, required=True),
            },
            key=f"agenda_fat_ed_{ano}_{mes}_{incluir_atrasadas}",
        )
        salvar = st.form_submit_button("💾 Salvar status")

    if salvar:
        mudancas = df.assign(novo=ed["Status"])
        mudancas = mudancas[mudancas["novo"] != mudancas["Status"]]
        if mudancas.empty:
            st.info("Nenhuma alteração.")
            return
        bloqueadas = int((~mudancas["_edit"]).sum())
        mudancas = mudancas[mudancas["_edit"]]
        # agrupa por contrato/item e regrava as parcelas daquele item
        alteradas = 0
        for (cid, item_id), grp in mudancas.groupby(["_cid", "_item"]):
            c = obter_contrato(col, ObjectId(cid))
            if not c:
                continue
            it = next((x for x in c.get("itens", []) if x["item_id"] == item_id), None)
            if not it:
                continue
            novos = dict(zip(grp["_n"], grp["novo"]))
            parcelas = it.get("parcelas", [])
            for p in parcelas:
                if p.get("n") in novos:
                    p["status"] = novos[p["n"]]
            if atualizar_item(col, c["_id"], item_id, {"parcelas": parcelas}):
                alteradas += len(novos)
        msg = f"{alteradas} parcela(s) atualizada(s)."
        if bloqueadas:
            msg += f" {bloqueadas} alteração(ões) ignorada(s): contrato de outro AM."
        st.session_state["agenda_flash"] = msg
        st.rerun()


def pagina_contratos_agenda(db):
    if not tem_acesso():
        st.warning("Você não tem permissão para acessar esta aba.")
        return

    col = get_contratos_col(db)
    st.markdown("<h2 style='text-align:center;'>📅 Vencimentos de Contratos</h2>", unsafe_allow_html=True)

    flash = st.session_state.pop("agenda_flash", None)
    if flash:
        st.success(flash)

    contratos = listar_contratos(col)
    if ve_todos() and st.checkbox("Mostrar só os meus contratos", key="agenda_so_meus"):
        contratos = [c for c in contratos if c.get("account_manager", {}).get("username") == usuario_atual()["username"]]
    if not contratos:
        st.info("Nenhum contrato cadastrado.")
        return

    _renovacoes(contratos)
    st.markdown("---")
    _faturamento(col, contratos)
