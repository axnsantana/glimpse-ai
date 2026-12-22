"""Your own LangGraph agent, and a team of them, on a page they can read and change.

    pip install "glimpse-ai[langgraph]" langchain-anthropic
    ANTHROPIC_API_KEY=... python examples/17_langgraph.py

/       One agent from LangChain's create_agent, with a tool of its own next to the page tools Glimpse adds.
        The line that connects it is middleware=[glimpse.LangGraphPage()].
/team   A LangGraph graph: two specialists read the table and the chart at the same time, and a lead answers.
        LangGraphPage(actions=False) keeps the specialists to reading, and answer_from=['lead'] shows only the
        lead's text. The others show as progress ("table_reader is working").

Try this, on either page:

1. Ask "Which region missed its target, and by how much in USD?". The agent reads the page with Glimpse's tools, and
   converts with its own. Open "What the assistant saw" to see the tool calls.
2. Ask "Set the Americas target to 580." That action changes app state, so you approve it on a card first. The
   table and the chart change, and Undo puts them back.

GLIMPSE_MODEL picks the model, in LangChain's own form, for example anthropic:claude-opus-5-5,
openai:gpt-5 with langchain-openai, or google_genai:gemini-flash-latest with langchain-google-genai.
neuralwatt:deepseek-v4.1-flash uses Neuralwatt's OpenAI-compatible API, with NEURALWATT_API_KEY and langchain-openai.
Without a key, the page still runs, with the offline demo engine, and says what is missing.
"""

import os
from typing import Any, Literal

from nicegui import ui

import glimpse

QUESTIONS = ['Which region missed its target, and by how much in USD?', 'Set the Americas target to 580.']
PROMPT = 'You are a sales analyst. Amounts on the page are in thousands of euros. For dollars, use eur_to_usd.'


def eur_to_usd(amount_eur: float) -> dict:
    """Convert an amount in euros to US dollars at today's rate."""
    rate = 1.08  # A fixed rate for the example. Your tool would call your own service.
    return {'amount_usd': round(amount_eur * rate, 2), 'rate': rate}


def default_model() -> str | None:
    if model := os.environ.get('GLIMPSE_MODEL'):
        return model
    if os.environ.get('ANTHROPIC_API_KEY'):
        return 'anthropic:claude-opus-5-5'
    return 'neuralwatt:deepseek-v4.1-flash' if os.environ.get('NEURALWATT_API_KEY') else None


def chat_model(model: str) -> Any:
    """Any LangChain chat model works. An OpenAI-compatible API is ChatOpenAI with its own base URL."""
    provider, _, name = model.partition(':')
    if provider == 'neuralwatt':
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=name, base_url='https://api.neuralwatt.com/v1', stream_usage=True,
                          api_key=os.environ['NEURALWATT_API_KEY'])
    from langchain.chat_models import init_chat_model

    return init_chat_model(model)


def sales_agent(model: str) -> Any:
    """Your agent, built with LangChain as usual, plus one line for Glimpse."""
    from langchain.agents import create_agent

    return create_agent(chat_model(model), tools=[eur_to_usd], system_prompt=PROMPT, name='sales_analyst',
                        middleware=[glimpse.LangGraphPage()])


def sales_team(model: str) -> Any:
    """Two specialists at the same time, then a lead who sees their reports and may act."""
    from langchain.agents import create_agent
    from langgraph.graph import START, MessagesState, StateGraph

    chat = chat_model(model)

    def specialist(name: str, source: str) -> Any:
        return create_agent(chat, name=name, middleware=[glimpse.LangGraphPage(actions=False)], system_prompt=(
            f'You are one specialist on a sales team. Report what the {source} says about the question, in a few '
            'short lines with exact numbers and [ref:element-id] citations. A lead reads your report and answers. The lead '
            'also converts currency and changes the page, so leave those to it, without saying that you cannot.'))

    lead = create_agent(chat, tools=[eur_to_usd], name='lead', middleware=[glimpse.LangGraphPage()], system_prompt=(
        f'{PROMPT} The last messages are reports from two specialists, one on the table and one on the chart. Check '
        'the numbers you rely on, say so if the table and the chart disagree, and answer the user. The user does not '
        'know about the specialists, so do not mention them or their reports.'))
    graph = StateGraph(MessagesState)
    graph.add_node('table_reader', specialist('table_reader', 'table'))
    graph.add_node('chart_reader', specialist('chart_reader', 'chart'))
    graph.add_node('lead', lead)
    graph.add_edge(START, 'table_reader').add_edge(START, 'chart_reader')
    graph.add_edge(['table_reader', 'chart_reader'], 'lead')
    return graph.compile()


def sales_page(make_engine: Any, title: str) -> None:
    sales = {'EMEA': [420, 455], 'Americas': [610, 572], 'APAC': [300, 318]}

    ui.label('Quarterly sales (EUR thousands)').classes('text-h4')
    table = ui.table(
        title='Sales against target',
        columns=[{'name': name, 'label': name.capitalize(), 'field': name} for name in ('region', 'target', 'actual')],
        rows=[],
    )
    chart = ui.echart({
        'title': {'text': 'Target and actual by region'}, 'legend': {'top': 'bottom'},
        'xAxis': {'type': 'category', 'data': list(sales)}, 'yAxis': {'type': 'value'},
        'series': [{'type': 'bar', 'name': 'Target', 'data': []}, {'type': 'bar', 'name': 'Actual', 'data': []}],
    })

    def refresh() -> None:
        table.rows = [{'region': region, 'target': target, 'actual': actual}
                      for region, (target, actual) in sales.items()]
        for number, series in enumerate(chart.options['series']):
            series['data'] = [values[number] for values in sales.values()]
        chart.update()

    refresh()

    @glimpse.action(label='Change a sales target')
    def set_target(region: Literal['EMEA', 'Americas', 'APAC'], target: int) -> glimpse.Undoable:
        """Change the sales target of one region, in thousands of euros."""
        before, sales[region][0] = sales[region][0], target
        refresh()

        def undo() -> None:
            sales[region][0] = before
            refresh()

        return glimpse.Undoable(f'The {region} target is now {target}, instead of {before}.', undo)

    model = default_model()
    engine: Any = 'offline'
    if model is None:
        ui.label('The agents are off: set ANTHROPIC_API_KEY, or GLIMPSE_MODEL and its key. The panel answers from '
                 'simple rules until then.').classes('text-caption text-grey-7')
    else:
        try:
            engine = make_engine(model)
        except ImportError as error:
            ui.label(f'The agents are off, because a package is missing: {error}').classes('text-caption text-negative')
    glimpse.attach(engine=engine, title=title, actions=[set_target], suggestions=QUESTIONS, open=True)


@ui.page('/')
def agent_page() -> None:
    sales_page(sales_agent, 'Assistant (LangGraph)')


@ui.page('/team')
def team_page() -> None:
    sales_page(lambda model: glimpse.LangGraphEngine(sales_team(model), answer_from=['lead']),
               'Assistant (LangGraph team)')


ui.run(title='Glimpse with LangGraph')
