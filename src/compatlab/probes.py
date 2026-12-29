"""Small offline tests, one per library. Each runs inside the environment it is testing.

usage: python probes.py <name> <report.json>

Models are tiny and start from random weights, and API calls go to a fake server on this machine,
so nothing is downloaded and no key is needed.
"""

import inspect
import json
import re
import sys
import tempfile
import threading
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

REPORT = {"ok": False, "step": "start"}
WORDS = "the cat sat on a mat and then it ran to see its old red hat".split()


@contextmanager
def step(name):
    """Remember what we are doing, so a failure or a crash can say where it happened."""
    REPORT["step"] = name
    save()
    yield


def save():
    with open(sys.argv[2], "w") as file:
        json.dump(REPORT, file)


def supported(function, **options):
    """Only the options this version of the library knows about."""
    known = inspect.signature(function).parameters
    return {name: value for name, value in options.items() if name in known}


# ---------------------------------------------------------------- shared pieces


def tiny_tokenizer():
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast

    names = ["[PAD]", "[UNK]", "[BOS]", "[EOS]", *dict.fromkeys(WORDS)]
    raw = Tokenizer(models.WordLevel({word: i for i, word in enumerate(names)}, unk_token="[UNK]"))
    raw.pre_tokenizer = pre_tokenizers.Whitespace()
    return PreTrainedTokenizerFast(
        tokenizer_object=raw, pad_token="[PAD]", unk_token="[UNK]", bos_token="[BOS]", eos_token="[EOS]",
        model_max_length=32, model_input_names=["input_ids", "attention_mask"],
    )  # fmt: skip


def tiny_llama():
    from transformers import LlamaConfig, LlamaForCausalLM

    return LlamaForCausalLM(
        LlamaConfig(
            vocab_size=64,
            hidden_size=16,
            intermediate_size=32,
            num_hidden_layers=2,
            num_attention_heads=2,
            num_key_value_heads=2,
            max_position_embeddings=64,
            pad_token_id=0,
            bos_token_id=2,
            eos_token_id=3,
        )  # fmt: skip
    )


@contextmanager
def fake_openai():
    """A server on this machine that answers like the OpenAI API."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            if self.path.endswith("/embeddings"):
                count = len(body["input"]) if isinstance(body["input"], list) else 1
                rows = [{"object": "embedding", "index": i, "embedding": [0.1] * 8} for i in range(count)]
                reply = {"object": "list", "model": "test", "data": rows, "usage": usage}
            else:
                message = {"role": "assistant", "content": "hello"}
                choice = {"index": 0, "finish_reason": "stop", "message": message}
                reply = {"id": "chat-1", "object": "chat.completion", "created": 0, "model": "test",
                         "choices": [choice], "usage": usage}  # fmt: skip
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()


# ---------------------------------------------------------------- one test per library


def torch():
    with step("import torch and numpy"):
        import numpy as np
        import torch
        from torch.utils.data import DataLoader, TensorDataset
    with step("share data with NumPy"):
        assert torch.from_numpy(np.ones(3, dtype="float32")).mul(2).numpy().sum() == 6
    with step("train a small network"):
        net = torch.nn.Linear(4, 1)
        optimizer = torch.optim.AdamW(net.parameters())
        for x, y in DataLoader(TensorDataset(torch.rand(8, 4), torch.rand(8, 1)), batch_size=4):
            torch.nn.functional.mse_loss(net(x), y).backward()
            optimizer.step()
    with step("save and load"), tempfile.TemporaryDirectory() as folder:
        torch.save(net.state_dict(), f"{folder}/net.pt")
        net.load_state_dict(torch.load(f"{folder}/net.pt"))


def transformers():
    with step("import transformers"):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments
    with step("run a model"):
        model = tiny_llama()
        ids = torch.randint(4, 20, (2, 8))
        model(input_ids=ids, labels=ids).loss.backward()
    with step("generate text"):
        model.generate(input_ids=ids, attention_mask=torch.ones_like(ids), max_new_tokens=3, do_sample=False)
    with step("save and load"), tempfile.TemporaryDirectory() as folder:
        model.save_pretrained(folder)
        tiny_tokenizer().save_pretrained(folder)
        AutoModelForCausalLM.from_pretrained(folder)
        assert AutoTokenizer.from_pretrained(folder)("the cat")["input_ids"]
    with step("train with Trainer"), tempfile.TemporaryDirectory() as folder:
        options = supported(
            TrainingArguments.__init__, output_dir=folder, max_steps=1, per_device_train_batch_size=2,
            use_cpu=True, report_to="none", save_strategy="no", disable_tqdm=True,
        )  # fmt: skip
        rows = [{"input_ids": ids[0], "labels": ids[0]}] * 4
        Trainer(model=model, args=TrainingArguments(**options), train_dataset=rows).train()


def peft():
    with step("import peft"):
        import torch
        from peft import LoraConfig, PeftModel, get_peft_model
    with step("add LoRA to a model"):
        config = LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM")
        model = get_peft_model(tiny_llama(), config)
    with step("train one step"):
        ids = torch.randint(4, 20, (2, 8))
        model(input_ids=ids, labels=ids).loss.backward()
    with step("save, load and merge the adapter"), tempfile.TemporaryDirectory() as folder:
        model.save_pretrained(folder)
        PeftModel.from_pretrained(tiny_llama(), folder).merge_and_unload()


def trl():
    with step("import trl"):
        from datasets import Dataset
        from peft import LoraConfig
        from trl import SFTConfig, SFTTrainer
    with step("fine-tune with SFTTrainer"), tempfile.TemporaryDirectory() as folder:
        options = supported(
            SFTConfig.__init__, output_dir=folder, max_steps=1, per_device_train_batch_size=2, use_cpu=True,
            bf16=False, fp16=False, report_to="none", save_strategy="no", disable_tqdm=True,
            dataset_text_field="text", max_length=16, max_seq_length=16,
        )  # fmt: skip
        tokenizer = tiny_tokenizer()
        named = supported(SFTTrainer.__init__, processing_class=tokenizer) or {"tokenizer": tokenizer}
        lora = LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM")
        rows = Dataset.from_dict({"text": [" ".join(WORDS[:10])] * 8})
        SFTTrainer(model=tiny_llama(), args=SFTConfig(**options), train_dataset=rows, peft_config=lora, **named).train()


def sentence_transformers():
    with step("import sentence-transformers"):
        from sentence_transformers import SentenceTransformer, util
        from transformers import BertConfig, BertModel
    with step("load a model"), tempfile.TemporaryDirectory() as folder:
        config = BertConfig(vocab_size=64, hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                            intermediate_size=32, max_position_embeddings=32)  # fmt: skip
        BertModel(config).save_pretrained(folder)
        tiny_tokenizer().save_pretrained(folder)
        model = SentenceTransformer(folder, device="cpu")
    with step("embed text"):
        vectors = model.encode(["the cat sat", "it ran"])
        assert vectors.shape == (2, 16)
    with step("compare two texts"):
        assert util.cos_sim(vectors[0], vectors[0]).item() > 0.99
    return vectors


def diffusers():
    with step("import diffusers"):
        from diffusers import AutoencoderKL, DDIMScheduler, StableDiffusionPipeline, UNet2DConditionModel
        from transformers import CLIPTextConfig, CLIPTextModel
    with step("build a tiny Stable Diffusion"):
        unet = UNet2DConditionModel(
            block_out_channels=(4, 8), layers_per_block=1, sample_size=32, in_channels=4, out_channels=4,
            down_block_types=("DownBlock2D", "CrossAttnDownBlock2D"),
            up_block_types=("CrossAttnUpBlock2D", "UpBlock2D"), cross_attention_dim=8, norm_num_groups=2,
        )  # fmt: skip
        vae = AutoencoderKL(
            block_out_channels=(4, 8), in_channels=3, out_channels=3, latent_channels=4, norm_num_groups=2,
            down_block_types=("DownEncoderBlock2D",) * 2, up_block_types=("UpDecoderBlock2D",) * 2,
        )  # fmt: skip
        text = CLIPTextModel(CLIPTextConfig(
            hidden_size=8, intermediate_size=16, num_attention_heads=2, num_hidden_layers=2, vocab_size=64,
            max_position_embeddings=32, pad_token_id=0, bos_token_id=2, eos_token_id=3,
        ))  # fmt: skip
        pipe = StableDiffusionPipeline(
            unet=unet, vae=vae, text_encoder=text, tokenizer=tiny_tokenizer(), scheduler=DDIMScheduler(),
            safety_checker=None, feature_extractor=None, requires_safety_checker=False,
        )  # fmt: skip
        pipe.set_progress_bar_config(disable=True)
    with step("make an image"):
        assert pipe("the cat sat", num_inference_steps=2, output_type="np").images.shape == (1, 64, 64, 3)


def torchvision():
    with step("import torchvision"):
        import torch
        import torchvision
        from PIL import Image
        from torchvision import transforms
    with step("run image operations"):
        boxes = torch.tensor([[0.0, 0.0, 9.0, 9.0], [1.0, 1.0, 9.0, 9.0]])
        torchvision.ops.nms(boxes, torch.tensor([0.9, 0.8]), 0.5)
    with step("transform an image"):
        transforms.Compose([transforms.Resize(16), transforms.ToTensor()])(Image.new("RGB", (32, 32)))
    with step("run a model"):
        torchvision.models.resnet18(weights=None)(torch.rand(2, 3, 32, 32))


def torchaudio():
    with step("import torchaudio"):
        import torch
        import torchaudio
    with step("make a spectrogram"):
        torchaudio.transforms.MelSpectrogram(sample_rate=16000, n_fft=400, n_mels=16)(torch.rand(1, 4000))
    with step("resample audio"):
        torchaudio.functional.resample(torch.rand(1, 4000), 16000, 8000)


def timm():
    with step("import timm"):
        import timm
        import torch
    with step("run a model"):
        assert timm.create_model("resnet18", pretrained=False, num_classes=3)(torch.rand(2, 3, 64, 64)).shape[1] == 3


def datasets():
    with step("import datasets"):
        from datasets import Dataset, load_from_disk
    with step("map and filter rows"):
        data = Dataset.from_dict({"text": WORDS[:6], "n": list(range(6))})
        data = data.map(lambda row: {"n": row["n"] + 1}).filter(lambda row: row["n"] > 2)
        assert data["n"][0] == 3
    with step("convert to NumPy and pandas"):
        assert data.with_format("numpy")[:2]["n"].sum() == 7
        assert len(data.to_pandas()) == 4
    with step("save and load"), tempfile.TemporaryDirectory() as folder:
        data.save_to_disk(folder)
        assert len(load_from_disk(folder)) == 4


def numpy_arrays():
    import numpy as np

    return np.random.default_rng(0).random((60, 4)).astype("float32")


def pandas():
    with step("import pandas"):
        import pandas as pd
    with step("group, join and convert a table"):
        table = pd.DataFrame(numpy_arrays(), columns=list("abcd"))
        table["key"] = ["x", "y"] * 30
        means = table.groupby("key").mean().reset_index()
        assert table.merge(means, on="key").to_numpy().shape == (60, 9)
        assert table["a"].rolling(3).mean().notna().sum() == 58


def sklearn():
    with step("import scikit-learn"):
        from sklearn.cluster import KMeans
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    with step("train and predict"):
        x = numpy_arrays()
        y = (x[:, 0] > 0.5).astype(int)
        for model in (RandomForestClassifier(5), make_pipeline(StandardScaler(), LogisticRegression())):
            assert model.fit(x, y).predict(x).shape == (60,)
        KMeans(2, n_init=1).fit(x)


def faiss():
    with step("import faiss"):
        import faiss
    with step("search vectors"):
        x = numpy_arrays()
        index = faiss.IndexFlatL2(4)
        index.add(x)
        assert index.search(x[:1], 2)[1][0][0] == 0


def chromadb():
    with step("import chromadb"):
        import chromadb
    with step("store vectors"):
        client = chromadb.EphemeralClient(settings=chromadb.Settings(anonymized_telemetry=False))
        docs = client.create_collection("docs", embedding_function=None)
        docs.add(ids=["a", "b"], embeddings=[[0.1, 0.2], [0.9, 0.8]], documents=["cat", "dog"])
    with step("search vectors"):
        assert docs.query(query_embeddings=[[0.1, 0.2]], n_results=1)["ids"] == [["a"]]


def openai():
    with step("import openai"):
        from openai import OpenAI
    with fake_openai() as url:
        with step("create a client"):
            client = OpenAI(api_key="test", base_url=url)
        with step("get a chat reply"):
            messages = [{"role": "user", "content": "hi"}]
            reply = client.chat.completions.create(model="gpt-4o-mini", messages=messages)
            assert reply.choices[0].message.content == "hello"
        with step("get embeddings"):
            client.embeddings.create(model="text-embedding-3-small", input=["hi"], encoding_format="float")


def langchain_openai():
    with step("import langchain-openai"):
        from langchain_core.output_parsers import StrOutputParser
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
    with fake_openai() as url:
        with step("create the chat model"):
            llm = ChatOpenAI(model="gpt-4o-mini", api_key="test", base_url=url)
        with step("run a chain"):
            chain = ChatPromptTemplate.from_messages([("human", "Say {word}")]) | llm | StrOutputParser()
            assert chain.invoke({"word": "hello"}) == "hello"
        with step("get embeddings"):
            embedder = OpenAIEmbeddings(
                model="text-embedding-3-small", api_key="test", base_url=url, check_embedding_ctx_length=False
            )
            assert len(embedder.embed_query("hi")) == 8


def langchain():
    with step("import langchain"):
        import langchain
        from langchain.chat_models import init_chat_model
        from langchain_core.tools import tool

    @tool
    def add(a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    with fake_openai() as url:
        with step("create the chat model"):
            llm = init_chat_model("gpt-4o-mini", model_provider="openai", api_key="test", base_url=url)
        with step("get a reply"):
            assert llm.invoke("hi").content == "hello"
        with step("run an agent with a tool"):
            if int(langchain.__version__.split(".")[0]) >= 1:
                from langchain.agents import create_agent

                create_agent(llm, tools=[add]).invoke({"messages": [("user", "hi")]})
            else:
                from langchain.agents import AgentExecutor, create_tool_calling_agent
                from langchain_core.prompts import ChatPromptTemplate

                prompt = ChatPromptTemplate.from_messages([("human", "{input}"), ("placeholder", "{agent_scratchpad}")])
                agent = create_tool_calling_agent(llm, [add], prompt)
                AgentExecutor(agent=agent, tools=[add]).invoke({"input": "hi"})


def langgraph():
    with step("import langgraph"):
        from langchain_core.messages import AIMessage
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.graph import END, START, MessagesState, StateGraph
    with step("build a graph"):
        graph = StateGraph(MessagesState)
        graph.add_node("reply", lambda state: {"messages": [AIMessage("hello")]})
        graph.add_edge(START, "reply")
        graph.add_edge("reply", END)
        app = graph.compile(checkpointer=MemorySaver())
    with step("run the graph"):
        thread = {"configurable": {"thread_id": "1"}}
        assert app.invoke({"messages": [("user", "hi")]}, thread)["messages"][-1].content == "hello"


def rag():
    with step("import langchain-chroma"):
        from langchain_chroma import Chroma
        from langchain_core.documents import Document
        from langchain_core.embeddings import DeterministicFakeEmbedding
    with step("index documents"):
        documents = [Document(page_content="cats sleep"), Document(page_content="dogs bark")]
        store = Chroma.from_documents(documents, DeterministicFakeEmbedding(size=8))
    with step("find the right document"):
        assert store.similarity_search("cats sleep", k=1)[0].page_content == "cats sleep"
    langchain()


def semantic_search():
    vectors = sentence_transformers()
    with step("search the embeddings"):
        import faiss

        index = faiss.IndexFlatIP(vectors.shape[1])
        index.add(vectors)
        assert index.search(vectors[:1], 1)[1].shape == (1, 1)


def vision():
    torchvision()
    timm()


def gradio():
    with step("import gradio"):
        import gradio as gr
        from gradio_client import Client

    def shout(text):
        return text.upper()

    with step("start an app"):
        demo = gr.Interface(fn=shout, inputs="text", outputs="text")
        _, url, _ = demo.launch(prevent_thread_lock=True, quiet=True, share=False)
    with step("call the app"):
        client = Client(url, verbose=False)
        name = next(iter(client.view_api(return_format="dict", print_info=False)["named_endpoints"]))
        assert client.predict("hi", api_name=name) == "HI"
        demo.close()


def selftest(how="pass"):
    with step("import"):
        if how == "fail":
            try:
                raise ImportError("cannot import name 'old' from 'hub' (/tmp/env/site-packages/hub/__init__.py)")
            except ImportError as problem:
                raise RuntimeError("Failed to import the model") from problem
        if how == "crash":
            import os

            os.abort()


# ---------------------------------------------------------------- reporting


def describe(problem):
    """The first cause of an error, with file paths that mean something on any machine."""
    final, seen = f"{type(problem).__name__}: {problem}", [problem]
    while problem.__cause__ is not None and problem.__cause__ not in seen:
        problem = problem.__cause__
        seen.append(problem)
    frames = traceback.extract_tb(problem.__traceback__)
    tops = [m[1] for f in reversed(frames) if (m := re.search(r"site-packages/([A-Za-z0-9_]+)", f.filename))]
    from importlib.metadata import packages_distributions

    owners = packages_distributions()
    packages = [owners.get(top, [top])[0] for top in dict.fromkeys(tops)]
    text = "".join(traceback.format_exception(type(problem), problem, problem.__traceback__, chain=False))
    return {
        "type": type(problem).__name__,
        "message": tidy(str(problem)),
        "final": tidy(final),
        "packages": packages,
        "traceback": tidy("\n".join(text.strip().splitlines()[-40:])),
    }


def tidy(text):
    text = re.sub(r"(?:/[^\s'\"():,/]+)*/site-packages/", "", text)
    text = re.sub(r"(?:/[^\s'\"():,/]+)*/lib/python3\.\d+/", "python/", text)
    return re.sub(r"(?:/[^\s'\"():,/]+)*/probe\.py", "probe.py", text)[:6000]


def main():
    name, _, option = sys.argv[1].partition(":")
    probe = globals()[name]
    try:
        probe(option) if option else probe()
        REPORT["ok"] = True
    except BaseException as problem:  # some libraries raise SystemExit or worse on import
        REPORT["error"] = describe(problem)
    save()


if __name__ == "__main__":
    main()
