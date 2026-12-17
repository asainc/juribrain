# AI Ready — nova experiência conversacional

**Data:** 2026-12-14 · **Responsável pela homologação:** a definir pela equipe.

## 1. Como executar

1. Extraia o ZIP completo, mantenha seu `.env` e configuração aprovados na raiz e execute backend/frontend pelo mesmo procedimento descrito no README principal. Não foram adicionadas dependências ao projeto; os recursos usam Angular, FastAPI, SQLite, openpyxl e Pillow (presente no lock) já existentes.
2. Abra `/chatbot` (ou `/chatbot/novo`, que redireciona). O menu do ecossistema aponta para a nova experiência. A página antiga está intacta em `/chatbot/classico`; o link **Versão clássica** permite retornar a ela a qualquer momento. A página clássica conserva o hub completo de cronologia, agenda, evidências e análise documental.
3. Clique **Nova conversa**, informe um GCPJ, número CNJ ou ConectaJur se desejar e envie uma pergunta. A seleção de fonte conserva os modos Automático, Base de dados (SQL) e Assistente corporativo. A disponibilidade do SQL é determinada pelo backend; o diagnóstico e a rechecagem ficam disponíveis na nova interface.
4. Clique na lupa e procure títulos, mensagens, identificadores registrados em referências explícitas, ou valores retornados em resultados tabulares. CNJ com e sem pontuação é pesquisável. A busca não varre arquivos anexados ou todos os registros da carteira. Não há serviço externo de indexação.
5. Arraste a divisória do painel para ajustar a largura (220–460 px, limitado ao viewport). A divisória também aceita setas do teclado. No celular, abra o menu pelo ícone de painel; o histórico é sobreposto para não comprimir a conversa.
6. O botão `+` abre as ferramentas. Anexe PDFs para análise e perguntas documentais, ou CSV/XLSX de identificadores para consultar a base SQL (não ambos na mesma consulta). Para listas, selecione previamente o tipo de identificador. Os anexos, fontes e rascunhos são isolados por conversa. A lista ativa continua sendo aplicada no backend; o frontend não executa SQL. Remover a lista encerra o filtro explicitamente. Se uma validação falhar, a lista anterior permanece ativa e identificada na interface.
7. As respostas SQL permitem baixar o Excel existente, abrir SQL e fontes e visualizar gráfico quando o resultado tem duas colunas, até 20 linhas e a segunda é numérica não negativa. O gráfico reflete exclusivamente as linhas retornadas e sinaliza truncamento.
8. Para PDFs, selecione área cível ou trabalhista. A primeira pergunta dispara análise e usa o workspace criado; **Analisar PDFs** retorna o panorama textual. Para a experiência documental completa, use o hub clássico. Os dois workspaces são independentes. A API tem TTL configurado; se expirou, remova e anexe novamente os arquivos (ou altere a área para invalidar o workspace). A remoção tenta descartar o contexto remoto.
9. Para mídia, use as opções abaixo. Não há busca automática de imagens na internet, envio a serviços públicos ou carga de HTML gerado por IA.

## 2. Imagens, áudio e provedor opcional

- **Criar imagem · diagrama:** com o `BRADESCO_TEXT_MODEL` configurado, envia somente o pedido ao `text_generator`. A IA retorna um JSON de título e passos; o backend valida e gera um SVG estático com texto escapado. O resultado aparece na conversa e pode ser baixado. É adequado para fluxos e infográficos simples, não para imagens fotográficas.
- **Ilustrar resposta:** ação explícita que envia o texto da resposta selecionada (até 1.800 caracteres, sem resultado SQL estruturado) para criação de um diagrama. Não inclui automaticamente anexos nem linhas SQL. A ilustração é marcada como gerada por IA, sem valor probatório. Para dados, prefira o gráfico calculado diretamente das linhas retornadas.
- **Adicionar áudio:** permite escutar arquivo local de até 20 MB (reprodução conforme codec do navegador). Transcrição exige provedor corporativo. A transcrição retorna como mensagem e pode ser copiada para formular novas perguntas. O áudio não é transmitido até solicitar transcrição. Não há envio a serviços externos por padrão.
- **Criar imagem livre:** exige provedor multimodal corporativo. O módulo original `gpt_bradesco.py` não expõe um contrato de geração de imagens ou áudio. Por isso, não foram presumidos endpoints, modelos, preços nem credenciais.

O time responsável pode configurar **um módulo Python aprovado** no `.env` central, por exemplo:

```ini
CHATBOT_MEDIA_PROVIDER_MODULE=corporate_chat_media
```

O exemplo acima é apenas um nome de módulo; não é um pacote já instalado. O módulo real deve ser importável pelo backend, utilizar as integrações autorizadas, respeitar timeout, limite, autenticação e TLS do ambiente e expor uma ou ambas as funções:

```python
# Interface esperada pelo adaptador; implemente no módulo corporativo aprovado.
def generate_image(prompt: str) -> bytes:
    """Retorna uma imagem PNG, JPEG ou WEBP em bytes (sem URL externa)."""
    raise NotImplementedError


def transcribe_audio(data: bytes, mime: str) -> str:
    """Transcreve o áudio pelo provedor autorizado e retorna texto."""
    raise NotImplementedError
```

O exemplo não é uma integração ativa. Não configure esse nome sem disponibilizar o módulo real. A API verifica quais funções existem; isso não garante que credenciais e serviço externo estejam funcionando. Imagens são validadas, recodificadas para PNG, sem metadados, com limite de 8 MB e 4 milhões de pixels; transcrições possuem limite de 40 mil caracteres. Áudios com MIME não suportado ou >20 MB são rejeitados. A API de mídia está atrás do mesmo gateway do chatbot. O provedor é configurado pelo operador, nunca pelo usuário da interface.

## 3. Organização e decisões técnicas

| Arquivo | Responsabilidade |
| --- | --- |
| `frontend/src/app/chatbot/chatbot-page.component.ts` | Página clássica, preservada byte a byte |
| `frontend/src/app/chatbot/experience/chat-experience.component.ts` | Orquestração da nova interface |
| `chat-experience.component.html` | Layout, histórico, mensagens e ferramentas |
| `chat-experience-layout.scss` | Estilos com escopo exclusivo `app-chat-experience` |
| `chat-history.ts` | Tipos, normalização e pesquisa local |
| `chat-session.service.ts` | Histórico temporário e isolamento por conversa |
| `chat-media-api.service.ts` | Contrato HTTP de mídia |
| `chat-icon.component.ts` | Ícones vetoriais locais |
| `applications/chatbot/backend/services/chat_media.py` | Geração e validação de mídia |
| `applications/chatbot/backend/routers/media.py` | Rotas adicionais protegidas |

**Decisões:** a nova rota substitui apenas o destino inicial do chatbot. As rotas clássicas, componentes e APIs existentes continuam disponíveis. O histórico é mantido em memória na aba, inclusive ao navegar a outra página do ecossistema, mas desaparece ao recarregar/fechar a aba. A decisão evita gravar informações jurídicas em `localStorage` ou atribuir dados a uma identidade de usuário não confirmada; persistência durável exige desenho de autenticação, retenção, autorização e descarte homologado. As mensagens anteriores são consultáveis no histórico, mas não são automaticamente reenviadas a cada pergunta: os serviços corporativo e SQL continuam usando seus contratos de pergunta individual. Para uma pergunta de continuação, explicite o contexto no texto. Cada conversa possui anexos próprios, e ações de envio/validação bloqueiam a troca de conversa durante o processamento para evitar respostas cruzadas. O modo de imagem não transmite automaticamente arquivos, identificadores ou resultados anteriores. O hub clássico permanece acessível e independente; não há migração automática de workspaces ou histórico do hub anterior.

## 4. Testes e homologação

- `python -m pytest -q tests/test_chatbot_media_experience.py tests/test_chatbot_analytics.py tests/test_chatbot_process_list.py tests/test_chat_service.py tests/test_bradesco_bridge.py`
- `cd frontend && npm test` (com dependências corporativas instaladas).
- `npm run build` no ambiente homologado (Angular 21.2.19 e versões fixadas no projeto).
- Teste manual: abrir a página, alternar entre nova e clássica, alterar largura, pesquisar três formatos de identificador, usar CSV fictício, exportar resultado, abrir gráfico, anexar PDF sintético, reproduzir áudio aprovado, criar diagrama e configurar o provedor opcional.
- Testar sessão multiusuário, expiração do contexto, limpeza no logout, política de mídia, acessibilidade e carga. A lista SQL delimita o escopo de negócio e não substitui autorização granular por usuário.

**Limitações:** os testes locais usam stubs para IA. Não há provedor corporativo de imagem livre/transcrição configurado na entrega. A importação Parquet real requer PyArrow; a compilação Angular/E2E e a chamada à IA corporativa devem ser homologadas. Antes de utilizar dados reais, validar com Jurídico, Compliance, Segurança e DPO as permissões, retenção, envio de mídias e de informações ao modelo, bem como o uso de histórico na aba.

## Atualização 17/12/2026

A nova experiência tem renomeação de conversa, workflow em lote com Excel e filtros SQL visíveis. As cores são configuráveis no início de `chat-experience-layout.scss`. A versão clássica recebeu exibição dos filtros e as mesmas cores em seus estilos locais; o restante do fluxo permanece independente. Consulte [GUIA_DATABASES_E_WORKFLOW.md](GUIA_DATABASES_E_WORKFLOW.md).
