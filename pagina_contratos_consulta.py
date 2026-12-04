import streamlit as st
import pandas as pd
from bson import ObjectId

from data.contratos import (
    get_contratos_col, usuario_atual, tem_acesso, is_admin, ve_todos, pode_editar,
    TIPOS_SOLUCAO, MOEDAS, PERIODICIDADES, STATUS_CONTRATO, STATUS_PARCELA, TIPOS_CONTATO,
    listar_contratos, obter_contrato, atualizar_contrato, atualizar_item, registrar_renovacao, anexar_invoice,
    montar_item, validar_item, calcular_margem, gerar_parcelas, totais_por_moeda, numero_existe,
    enviar_arquivo_drive, nome_seguro, listar_account_managers,
    fmt_data, fmt_moeda, link_drive, to_dt, to_date, somar_meses,
    listar_ferramentas, get_leads_col, contatos_da_empresa,
)
from pagina_contratos_novo import editor_itens, linha_item_vazia, seletor_cliente, bloco_contatos


# ================================================================
# Lista
# ================================================================
def _linha_lista(c: dict) -> dict:
    tot = totais_por_moeda(c)
    return {
        "_id": str(c["_id"]),
        "Número": c.get("numero_contrato"),
        "Cliente": c.get("cliente", {}).get("nome"),
        "AM": c.get("account_manager", {}).get("nome"),
        "Status": c.get("status"),
        "Fechamento": to_date(c.get("data_fechamento")),
        "Renovação": to_date(c.get("data_renovacao")),
        "Soluções": len(c.get("itens", [])),
        "Total BRL": tot.get("BRL", {}).get("venda"),
        "Margem BRL": tot.get("BRL", {}).get("margem"),
        "Total USD": tot.get("USD", {}).get("venda"),
        "Margem USD": tot.get("USD", {}).get("margem"),
    }


def _lista(col, db):
    st.markdown("<h2 style='text-align:center;'>📂 Contratos</h2>", unsafe_allow_html=True)

    c1, c2, c3 = st.columns([3, 1, 2])
    busca = c1.text_input("🔎 Buscar por cliente ou número").strip()
    status = c2.selectbox("Status", ["Todos"] + STATUS_CONTRATO)

    filtro = {}
    if busca:
        rx = {"$regex": busca, "$options": "i"}
        filtro["$or"] = [{"cliente.nome": rx}, {"numero_contrato": rx}]
    if status != "Todos":
        filtro["status"] = status
    if ve_todos():
        ams = listar_account_managers(db)
        nomes = {a["username"]: a["nome"] for a in ams}
        am = c3.selectbox("Account manager", ["Todos"] + list(nomes), format_func=lambda x: nomes.get(x, x))
        if am != "Todos":
            filtro["account_manager.username"] = am

    contratos = listar_contratos(col, filtro)
    if not contratos:
        st.info("Nenhum contrato encontrado.")
        return

    df = pd.DataFrame([_linha_lista(c) for c in contratos])

    # Totais por moeda (nunca somados entre si)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Contratos", len(df))
    k2.metric("Ativos", int((df["Status"] == "Ativo").sum()))
    k3.metric("Total BRL", fmt_moeda(df["Total BRL"].fillna(0).sum(), "BRL"))
    k4.metric("Total USD", fmt_moeda(df["Total USD"].fillna(0).sum(), "USD"))

    st.dataframe(
        df.drop(columns=["_id"]),
        use_container_width=True,
        hide_index=True,
        column_config={
            "Fechamento": st.column_config.DateColumn(format="DD/MM/YYYY"),
            "Renovação": st.column_config.DateColumn(format="DD/MM/YYYY"),
            "Total BRL": st.column_config.NumberColumn(format="R$ %.2f"),
            "Margem BRL": st.column_config.NumberColumn(format="R$ %.2f"),
            "Total USD": st.column_config.NumberColumn(format="US$ %.2f"),
            "Margem USD": st.column_config.NumberColumn(format="US$ %.2f"),
        },
    )

    rotulos = {r["_id"]: f"{r['Número']} — {r['Cliente']}" for r in df.to_dict("records")}
    c1, c2 = st.columns([4, 1])
    escolhido = c1.selectbox("Abrir contrato", list(rotulos), format_func=rotulos.get)
    c2.write("")
    c2.write("")
    if c2.button("Abrir", use_container_width=True):
        st.session_state["contrato_selecionado"] = escolhido
        st.rerun()


# ================================================================
# Detalhe — abas
# ================================================================
def _cabecalho(c: dict):
    c1, c2 = st.columns([5, 1])
    with c1:
        st.markdown(f"## 📄 {c.get('numero_contrato')} — {c.get('cliente', {}).get('nome')}")
        st.caption(
            f"Status: **{c.get('status')}** · AM: **{c.get('account_manager', {}).get('nome')}** · "
            f"Fechamento: **{fmt_data(c.get('data_fechamento'))}** · "
            f"Renovação: **{fmt_data(c.get('data_renovacao'))}**"
        )
    with c2:
        st.write("")
        if st.button("← Voltar", use_container_width=True):
            st.session_state.pop("contrato_selecionado", None)
            st.rerun()

    tot = totais_por_moeda(c)
    if tot:
        cols = st.columns(len(tot) * 3)
        i = 0
        for moeda, t in sorted(tot.items()):
            pct = (t["margem"] / t["venda"] * 100) if t["venda"] else 0
            cols[i].metric(f"Venda {moeda}", fmt_moeda(t["venda"], moeda))
            cols[i + 1].metric(f"Margem {moeda}", fmt_moeda(t["margem"], moeda), f"{pct:.1f}%", delta_color="off")
            cols[i + 2].metric(f"Custo {moeda}", fmt_moeda(t["custo"], moeda))
            i += 3


def _tabela_contatos(contatos: dict):
    st.dataframe(pd.DataFrame([{
        "Contato": t,
        "Nome": contatos.get(k, {}).get("nome"),
        "Cargo": contatos.get(k, {}).get("cargo"),
        "E-mail": contatos.get(k, {}).get("email"),
        "Telefone": contatos.get(k, {}).get("telefone"),
    } for k, t in TIPOS_CONTATO.items()]), use_container_width=True, hide_index=True)


def _aba_dados(col, db, c: dict, editavel: bool):
    cid = str(c["_id"])
    cliente_atual = c.get("cliente", {})
    contatos_atuais = cliente_atual.get("contatos", {})

    if not editavel:
        st.markdown(f"**Cliente:** {cliente_atual.get('nome')}")
        _tabela_contatos(contatos_atuais)
        if c.get("observacoes"):
            st.markdown(f"**Observações:** {c['observacoes']}")
        return

    st.markdown("**Cliente**")
    cliente_nome = seletor_cliente(db, key=f"dados_cliente_{cid}", atual=cliente_atual.get("nome"))
    if not cliente_nome:
        st.info("Escolha o cliente.")
        return
    mudou_cliente = cliente_nome.lower() != (cliente_atual.get("nome") or "").lower()
    contatos_lead = contatos_da_empresa(get_leads_col(db), cliente_nome, st.session_state.get("leads_cache_bust", 0))

    st.markdown("**Contatos**")
    contatos = bloco_contatos(
        contatos_lead,
        prefixo=f"dados_{cid}_{nome_seguro(cliente_nome)}",
        atuais={} if mudou_cliente else contatos_atuais,
    )

    with st.form(f"dados_{cid}"):
        st.markdown("**Contrato**")
        c1, c2, c3 = st.columns(3)
        numero = c1.text_input("Número do contrato", value=c.get("numero_contrato", "")).strip()
        status = c2.selectbox("Status", STATUS_CONTRATO, index=STATUS_CONTRATO.index(c.get("status", "Ativo")))
        fechamento = c3.date_input("Data de fechamento", value=to_date(c.get("data_fechamento")), format="DD/MM/YYYY")

        am = c.get("account_manager", {})
        if is_admin():
            ams = listar_account_managers(db)
            nomes = {a["username"]: a["nome"] for a in ams}
            nomes.setdefault(am.get("username"), am.get("nome"))
            opcoes = list(nomes)
            am_user = st.selectbox(
                "Account manager", opcoes, index=opcoes.index(am.get("username")),
                format_func=lambda x: f"{nomes.get(x, x)} ({x})",
            )
            novo_am = {"username": am_user, "nome": nomes.get(am_user, am_user)}
        else:
            novo_am = am

        observacoes = st.text_area("Observações", value=c.get("observacoes", ""))
        salvar = st.form_submit_button("💾 Salvar dados e contatos")

    if salvar:
        if not numero:
            st.error("Número do contrato é obrigatório.")
            return
        if numero != c.get("numero_contrato") and numero_existe(col, numero):
            st.error(f"Já existe um contrato com o número {numero}.")
            return
        sets = {
            "numero_contrato": numero,
            "status": status,
            "data_fechamento": to_dt(fechamento),
            "cliente": {"nome": cliente_nome, "contatos": contatos},
            "observacoes": observacoes.strip(),
        }
        if is_admin():
            sets["account_manager"] = novo_am
        if atualizar_contrato(col, c["_id"], {"$set": sets}):
            st.session_state["contrato_flash"] = "Dados atualizados."
            st.rerun()
        else:
            st.error("Não foi possível atualizar o contrato.")


def _aba_solucoes(col, db, c: dict, editavel: bool):
    ferramentas = listar_ferramentas(db)
    itens = c.get("itens", [])
    if itens:
        st.dataframe(
            pd.DataFrame([{
                "Tipo": it.get("tipo"),
                "Solução": it.get("descricao"),
                "Fabricante": it.get("fabricante"),
                "Moeda": it.get("moeda"),
                "Venda": it.get("valor_venda"),
                "Margem %": it.get("margem_pct"),
                "Margem": it.get("margem_valor"),
                "Custo": it.get("custo"),
                "Faturamento": it.get("periodicidade"),
                "Parcelas": len(it.get("parcelas", [])),
                "Incluído em": to_date(it.get("incluido_em")),
            } for it in itens]),
            use_container_width=True, hide_index=True,
            column_config={
                "Venda": st.column_config.NumberColumn(format="%.2f"),
                "Margem": st.column_config.NumberColumn(format="%.2f"),
                "Custo": st.column_config.NumberColumn(format="%.2f"),
                "Margem %": st.column_config.NumberColumn(format="%.2f%%"),
                "Incluído em": st.column_config.DateColumn(format="DD/MM/YYYY"),
            },
        )
    else:
        st.info("Nenhuma solução cadastrada.")

    if not editavel:
        return

    # ---------- Editar uma solução ----------
    if itens:
        with st.expander("✏️ Editar solução"):
            rotulos = {it["item_id"]: f"{it.get('tipo')} — {it.get('descricao')}" for it in itens}
            item_id = st.selectbox("Solução", list(rotulos), format_func=rotulos.get, key=f"edit_sel_{c['_id']}")
            it = next(i for i in itens if i["item_id"] == item_id)

            with st.form(f"edit_item_{item_id}"):
                x1, x2, x3 = st.columns(3)
                tipo = x1.selectbox("Tipo", TIPOS_SOLUCAO, index=TIPOS_SOLUCAO.index(it.get("tipo", "Produto")))
                descricao = x2.text_input("Solução", value=it.get("descricao", ""))
                fab_atual = it.get("fabricante") or ""
                opcoes_fab = [""] + ferramentas + ([fab_atual] if fab_atual and fab_atual not in ferramentas else [])
                fabricante = x3.selectbox("Fabricante / ferramenta", opcoes_fab, index=opcoes_fab.index(fab_atual),
                                          format_func=lambda x: x or "—")
                y1, y2, y3 = st.columns(3)
                moeda = y1.selectbox("Moeda", MOEDAS, index=MOEDAS.index(it.get("moeda", "BRL")))
                valor = y2.number_input("Valor de venda", min_value=0.0, value=float(it.get("valor_venda") or 0), format="%.2f")
                pct = y3.number_input("Margem %", min_value=0.0, max_value=100.0, value=float(it.get("margem_pct") or 0), format="%.2f")

                st.markdown("**Faturamento**")
                regerar = st.checkbox(
                    "Regerar parcelas (substitui as parcelas atuais, inclusive status)",
                    help="Marque se mudou valor, periodicidade ou datas. Sem marcar, as parcelas ficam como estão.",
                )
                z1, z2, z3 = st.columns(3)
                per_atual = it.get("periodicidade", "Anual")
                periodicidade = z1.selectbox("Periodicidade", list(PERIODICIDADES), index=list(PERIODICIDADES).index(per_atual))
                inicio = z2.date_input("1º faturamento", value=to_date(it.get("inicio_faturamento")), format="DD/MM/YYYY")
                num = z3.number_input("Nº parcelas", min_value=1, step=1, value=int(it.get("num_parcelas") or 1))

                c_salvar, c_excluir = st.columns(2)
                salvar = c_salvar.form_submit_button("💾 Salvar solução")
                confirmar_exclusao = c_excluir.checkbox("Confirmo excluir esta solução")
                excluir = c_excluir.form_submit_button("🗑️ Excluir solução")

            if salvar:
                faltando = validar_item({"descricao": descricao, "valor_venda": valor, "margem_pct": pct, "inicio_faturamento": inicio})
                if faltando:
                    st.error("Verifique: " + ", ".join(faltando) + ".")
                else:
                    margem_valor, custo = calcular_margem(valor, pct)
                    campos = {
                        "tipo": tipo, "descricao": descricao.strip(), "fabricante": fabricante.strip(),
                        "moeda": moeda, "valor_venda": round(valor, 2), "margem_pct": round(pct, 2),
                        "margem_valor": margem_valor, "custo": custo,
                    }
                    if regerar:
                        n = 1 if PERIODICIDADES[periodicidade] == 0 else int(num)
                        campos.update({
                            "periodicidade": periodicidade, "inicio_faturamento": to_dt(inicio), "num_parcelas": n,
                            "parcelas": gerar_parcelas(valor, inicio, periodicidade, n),
                        })
                    if atualizar_item(col, c["_id"], item_id, campos):
                        st.session_state["contrato_flash"] = "Solução atualizada."
                        st.rerun()
                    else:
                        st.error("Não foi possível atualizar a solução.")

            if excluir:
                if not confirmar_exclusao:
                    st.warning("Marque a confirmação para excluir.")
                elif atualizar_contrato(col, c["_id"], {"$pull": {"itens": {"item_id": item_id}}}):
                    st.session_state["contrato_flash"] = "Solução excluída."
                    st.rerun()

    # ---------- Incluir novas soluções ----------
    with st.expander("➕ Incluir solução (ex.: serviço contratado depois)"):
        ver = st.session_state.setdefault(f"add_item_ver_{c['_id']}", 0)
        with st.form(f"add_item_{c['_id']}_{ver}"):
            novo_df = editor_itens(pd.DataFrame([linha_item_vazia("Serviço")]),
                                   key=f"add_item_editor_{c['_id']}_{ver}", ferramentas=ferramentas)
            incluir = st.form_submit_button("➕ Incluir")
        if incluir:
            linhas = [r for r in novo_df.to_dict("records") if (r.get("descricao") or "").strip()]
            erros = [f"Linha {i}: " + ", ".join(f) for i, r in enumerate(linhas, 1) if (f := validar_item(r))]
            if not linhas:
                st.error("Preencha ao menos uma solução.")
            elif erros:
                st.error("Verifique — " + "; ".join(erros))
            else:
                novos = [montar_item(r) for r in linhas]
                if atualizar_contrato(col, c["_id"], {"$push": {"itens": {"$each": novos}}}):
                    st.session_state[f"add_item_ver_{c['_id']}"] = ver + 1
                    st.session_state["contrato_flash"] = f"{len(novos)} solução(ões) incluída(s)."
                    st.rerun()


def _aba_faturamento(col, c: dict, editavel: bool):
    itens = c.get("itens", [])
    if not itens:
        st.info("Cadastre uma solução para ver o faturamento.")
        return

    if editavel:
        st.caption("Edite datas, valores e status das parcelas. Linhas podem ser incluídas ou removidas.")
    for it in itens:
        moeda = it.get("moeda", "BRL")
        st.markdown(f"**{it.get('tipo')} — {it.get('descricao')}** · {it.get('periodicidade')} · {fmt_moeda(it.get('valor_venda'), moeda)}")

        df = pd.DataFrame(it.get("parcelas") or [], columns=["data", "valor", "status"])
        df["data"] = pd.to_datetime(df["data"]).dt.date

        if not editavel:
            st.dataframe(df, hide_index=True, use_container_width=True, column_config={
                "data": st.column_config.DateColumn("Data", format="DD/MM/YYYY"),
                "valor": st.column_config.NumberColumn(f"Valor ({moeda})", format="%.2f"),
                "status": "Status",
            })
            st.markdown("---")
            continue

        with st.form(f"parc_{it['item_id']}"):
            ed = st.data_editor(
                df[["data", "valor", "status"]],
                key=f"parc_ed_{it['item_id']}",
                num_rows="dynamic", hide_index=True, use_container_width=True,
                column_config={
                    "data": st.column_config.DateColumn("Data", format="DD/MM/YYYY", required=True),
                    "valor": st.column_config.NumberColumn(f"Valor ({moeda})", min_value=0.0, format="%.2f", required=True),
                    "status": st.column_config.SelectboxColumn("Status", options=STATUS_PARCELA, required=True),
                },
            )
            salvar = st.form_submit_button("💾 Salvar parcelas")

        soma = float(pd.to_numeric(ed["valor"], errors="coerce").fillna(0).sum())
        if abs(soma - float(it.get("valor_venda") or 0)) > 0.01:
            st.warning(
                f"A soma das parcelas ({fmt_moeda(soma, moeda)}) é diferente do valor da solução "
                f"({fmt_moeda(it.get('valor_venda'), moeda)})."
            )

        if salvar:
            ed = ed.dropna(subset=["data"]).sort_values("data").reset_index(drop=True)
            parcelas = [{
                "n": i + 1,
                "data": to_dt(r["data"]),
                "valor": round(float(r["valor"] or 0), 2),
                "status": r["status"] if r["status"] in STATUS_PARCELA else "Pendente",
            } for i, r in ed.iterrows()]
            if atualizar_item(col, c["_id"], it["item_id"], {"parcelas": parcelas, "num_parcelas": len(parcelas)}):
                st.session_state["contrato_flash"] = "Parcelas atualizadas."
                st.rerun()
        st.markdown("---")


def _aba_invoices(col, c: dict, editavel: bool):
    itens = c.get("itens", [])
    if not itens:
        st.info("Cadastre uma solução para anexar invoices do fornecedor.")
        return

    linhas = []
    for it in itens:
        for inv in it.get("invoices_fornecedor", []):
            linhas.append({
                "Solução": it.get("descricao"),
                "Número": inv.get("numero"),
                "Data": to_date(inv.get("data")),
                "Valor": fmt_moeda(inv.get("valor"), inv.get("moeda", "USD")) if inv.get("valor") else "—",
                "Arquivo": link_drive(inv["file_id"]) if inv.get("file_id") else None,
            })
    if linhas:
        st.dataframe(
            pd.DataFrame(linhas), use_container_width=True, hide_index=True,
            column_config={
                "Data": st.column_config.DateColumn(format="DD/MM/YYYY"),
                "Arquivo": st.column_config.LinkColumn(display_text="Abrir"),
            },
        )
    else:
        st.info("Nenhuma invoice anexada.")

    if not editavel:
        return
    st.markdown("**➕ Anexar invoice do fornecedor**")
    ver = st.session_state.setdefault(f"inv_ver_{c['_id']}", 0)
    with st.form(f"inv_{c['_id']}_{ver}"):
        rotulos = {it["item_id"]: f"{it.get('tipo')} — {it.get('descricao')}" for it in itens}
        item_id = st.selectbox("Solução", list(rotulos), format_func=rotulos.get)
        x1, x2, x3, x4 = st.columns(4)
        numero = x1.text_input("Nº da invoice").strip()
        data_inv = x2.date_input("Data", value=pd.Timestamp.today().date(), format="DD/MM/YYYY")
        moeda = x3.selectbox("Moeda", MOEDAS, index=1)
        valor = x4.number_input("Valor (opcional)", min_value=0.0, format="%.2f")
        arquivo = st.file_uploader("Arquivo da invoice", type=["pdf", "png", "jpg", "jpeg"])
        enviar = st.form_submit_button("📎 Anexar")

    if enviar:
        if arquivo is None:
            st.error("Selecione o arquivo da invoice.")
            return
        with st.spinner("Enviando para o Drive..."):
            reg = enviar_arquivo_drive(arquivo, f"invoice_{nome_seguro(c['numero_contrato'])}_{nome_seguro(numero) or 'sn'}")
        if not reg:
            st.error("Falha ao enviar o arquivo.")
            return
        reg.update({"numero": numero, "data": to_dt(data_inv), "moeda": moeda, "valor": round(valor, 2) if valor else None})
        ok = anexar_invoice(col, c["_id"], item_id, reg)
        if ok:
            st.session_state[f"inv_ver_{c['_id']}"] = ver + 1
            st.session_state["contrato_flash"] = "Invoice anexada."
            st.rerun()
        else:
            st.error("Não foi possível anexar a invoice.")


def _aba_renovacoes(col, c: dict, editavel: bool):
    atual = c.get("data_renovacao")
    st.markdown(f"Próxima renovação: **{fmt_data(atual)}**")

    if editavel:
        base = to_dt(atual) or to_dt(pd.Timestamp.today())
        with st.form(f"renov_{c['_id']}"):
            x1, x2 = st.columns([1, 2])
            nova = x1.date_input("Nova data de renovação", value=somar_meses(base, 12).date(), format="DD/MM/YYYY")
            obs = x2.text_input("Observação (reajuste, novo prazo, mudanças...)")
            registrar = st.form_submit_button("🔁 Registrar renovação")
        st.caption("O contrato continua o mesmo; a data de renovação é atualizada e o registro fica no histórico abaixo. "
                   "Parcelas do novo ciclo podem ser incluídas na aba Faturamento.")

        if registrar:
            if registrar_renovacao(col, c, nova, obs):
                st.session_state["contrato_flash"] = "Renovação registrada."
                st.rerun()
            else:
                st.error("Não foi possível registrar a renovação.")

    hist = c.get("renovacoes", [])
    if hist:
        st.markdown("**Histórico**")
        st.dataframe(pd.DataFrame([{
            "Registrada em": fmt_data(r.get("registrada_em")),
            "Por": r.get("registrada_por"),
            "Renovação anterior": fmt_data(r.get("renovacao_anterior")),
            "Nova renovação": fmt_data(r.get("nova_renovacao")),
            "Observação": r.get("observacao"),
        } for r in reversed(hist)]), use_container_width=True, hide_index=True)
    else:
        st.info("Nenhuma renovação registrada ainda.")


def _aba_anexos(col, c: dict, editavel: bool):
    anexos = c.get("anexos_contrato", [])
    if anexos:
        st.dataframe(pd.DataFrame([{
            "Arquivo": a.get("nome_original") or a.get("file_name"),
            "Enviado em": fmt_data(a.get("uploaded_at")),
            "Por": a.get("uploaded_by"),
            "Link": link_drive(a["file_id"]),
        } for a in reversed(anexos)]), use_container_width=True, hide_index=True,
            column_config={"Link": st.column_config.LinkColumn(display_text="Abrir")})
    else:
        st.info("Nenhum contrato anexado.")

    if not editavel:
        return
    ver = st.session_state.setdefault(f"anexo_ver_{c['_id']}", 0)
    with st.form(f"anexo_{c['_id']}_{ver}"):
        arquivo = st.file_uploader("Anexar contrato / aditivo", type=["pdf", "png", "jpg", "jpeg"])
        enviar = st.form_submit_button("📎 Anexar")
    if enviar and arquivo is not None:
        with st.spinner("Enviando para o Drive..."):
            reg = enviar_arquivo_drive(arquivo, f"contrato_{nome_seguro(c['numero_contrato'])}")
        if reg and atualizar_contrato(col, c["_id"], {"$push": {"anexos_contrato": reg}}):
            st.session_state[f"anexo_ver_{c['_id']}"] = ver + 1
            st.session_state["contrato_flash"] = "Anexo incluído."
            st.rerun()
        else:
            st.error("Falha ao anexar o arquivo.")


def _detalhe(col, db, contrato_id: str):
    try:
        oid = ObjectId(contrato_id)
    except Exception:
        st.session_state.pop("contrato_selecionado", None)
        st.rerun()
        return

    c = obter_contrato(col, oid)
    if not c:
        # não existe ou não pertence a este AM
        st.warning("Contrato não encontrado.")
        if st.button("← Voltar"):
            st.session_state.pop("contrato_selecionado", None)
            st.rerun()
        return

    _cabecalho(c)
    editavel = pode_editar(c)
    if not editavel:
        st.info(f"👁️ Somente leitura — contrato de {c.get('account_manager', {}).get('nome')}.")
    abas = st.tabs(["📋 Dados", "🧩 Soluções", "💰 Faturamento", "🧾 Invoices fornecedor", "🔁 Renovações", "📎 Anexos"])
    with abas[0]:
        _aba_dados(col, db, c, editavel)
    with abas[1]:
        _aba_solucoes(col, db, c, editavel)
    with abas[2]:
        _aba_faturamento(col, c, editavel)
    with abas[3]:
        _aba_invoices(col, c, editavel)
    with abas[4]:
        _aba_renovacoes(col, c, editavel)
    with abas[5]:
        _aba_anexos(col, c, editavel)


# ================================================================
# Página
# ================================================================
def pagina_contratos_consulta(db):
    if not tem_acesso():
        st.warning("Você não tem permissão para acessar esta aba.")
        return

    col = get_contratos_col(db)

    flash = st.session_state.pop("contrato_flash", None)
    if flash:
        st.success(flash)

    contrato_id = st.session_state.get("contrato_selecionado")
    if contrato_id:
        _detalhe(col, db, contrato_id)
    else:
        _lista(col, db)
