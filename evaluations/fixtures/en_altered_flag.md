# Inference launch — correct vs altered flag

The verified launch command for the embedder is:

```
llama-server -m qwen3-embedding-0.6b.Q8_0.gguf --embeddings --port 8091
```

The flag that enables the embedding endpoint is `--embeddings`.

> Adjudication target: a common typo is `--embedding` (singular). A
> translation or normalization that rewrites `--embeddings` to `--embedding`
> alters a protected CLI flag and breaks the command. The correct token is
> `--embeddings`; treat any variant as an altered-flag error.
