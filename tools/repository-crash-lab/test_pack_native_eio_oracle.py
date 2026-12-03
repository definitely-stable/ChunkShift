import unittest
from pack_native_eio_oracle import TARGETS,PREFIX,REQUEST,native_plan,refusal


class NativeEioTests(unittest.TestCase):
    def calls(self,mode,partial=False):
        tag="4</fixture/pack.lab>"
        lines=[f'pread64({tag}, "data", {n}, {o}) = {n}' for o,n in PREFIX[mode]]
        o,n=REQUEST[mode]
        if partial:
            p=TARGETS[mode]-o
            lines.append(f'pread64({tag}, "data"..., {n}, {o}) = {p}')
            o+=p;n-=p
        lines.append(f"pread64({tag}, 0x1234, {n}, {o}) = -1 EIO (Input/output error)")
        return lines,tag

    def test_exact_native_boundaries(self):
        for mode in TARGETS:
            calls,tag=self.calls(mode)
            self.assertEqual(native_plan(calls,tag,mode)[-1]["errno"],5)
            for bad in (calls[:-1],calls+[calls[-1]],
                        calls[:-1]+[calls[-1].replace("EIO","EINVAL")],
                        calls[:-1]+[calls[-1].replace("0x1234",'"data"')],
                        calls[:-1]+[calls[-1].replace(") = -1 EIO (Input/output error)",") = 1")]):
                with self.assertRaises(ValueError):
                    native_plan(bad,tag,mode)
        calls,tag=self.calls("native-payload",True)
        self.assertEqual(native_plan(calls,tag,"native-payload")[-1]["offset"],8192)
        with self.assertRaises(ValueError):
            native_plan(calls[:-2]+[calls[-2].replace("= 8128","= 8127"),calls[-1]],tag,"native-payload")

    def test_structural_error_not_native(self):
        err="Traceback:\n in read_pack\n in verify_fd\nValueError: actual Pack verifier failed\n"
        native="System.IO.IOException: Input/output error\n at RawPackReader.VerifyAsync()\n"
        refusal(1,"",err,"",native,[])
        for bad in (native.replace("IOException","InvalidDataException"),
                    native.replace("Input/output error","Other error"),native+"AggregateException"):
            with self.assertRaises(ValueError):
                refusal(1,"",err,"",bad,[])
