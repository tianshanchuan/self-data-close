"""p4_score_parallel.py 的多进程工作函数，单独放在一个可导入的模块里。

为什么要单独成文件：macOS 上多进程用 spawn 方式启动子进程，子进程要重新 import 函数所在的模块。
如果函数写在用 Jupyter %run 运行的脚本里，子进程找不到它们，会反复报错、反复重启，
主进程一直等不到结果，表现就是"卡住、不打印"。放进普通模块后，子进程能正常 import。
"""
_lid = None  # 每个子进程自己的 fastText 模型（全局变量在各进程里互不影响）


def lid_init(path):  # 进程池的初始化函数：每个子进程启动时调用一次，只加载一次模型
    global _lid  # global：在函数里给模块级变量赋值
    import fasttext

    _lid = fasttext.load_model(path)


def lid_chunk(texts):  # 子进程里执行：识别一块文本的语言
    try:
        labels, probs = _lid.predict(texts, k=1)  # k=1 只要最可能的一种语言
    except ValueError:  # fasttext 0.9 与 numpy 2 不兼容会报 "Unable to avoid copy"，改调底层接口
        labels, probs = _lid.f.multilinePredict(texts, 1, 0.0, "strict")  # 底层 C++ 接口：返回同样的 (标签列表, 概率列表)
    return [l[0].replace("__label__", "") for l in labels], [float(p[0]) for p in probs]
