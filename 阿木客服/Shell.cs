using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Drawing;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Reflection;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Start {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern bool SetDllDirectory(string path);
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static string PathOf(string p){return Path.Combine(Root,p);}
    internal static void Shortcut(){
        string file=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"阿木客服.lnk");
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic shortcut=shell.CreateShortcut(file);
        shortcut.TargetPath=Application.ExecutablePath;
        shortcut.WorkingDirectory=Root;
        shortcut.Description="阿木客服";
        string ico=PathOf(@"界面组件\brand.ico");
        shortcut.IconLocation=(File.Exists(ico)?ico:Application.ExecutablePath)+",0";
        shortcut.Save();
    }
    [STAThread] static void Main(string[] args) {
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        try {
            if(args.Contains("--shortcut")){Shortcut();return;}
            string lib=PathOf("界面组件");
            SetDllDirectory(lib);
            AppDomain.CurrentDomain.AssemblyResolve+=(s,e)=>{
                var path=Path.Combine(lib,new AssemblyName(e.Name).Name+".dll");
                return File.Exists(path)?Assembly.LoadFrom(path):null;
            };
            Directory.CreateDirectory(PathOf("资料"));
            using(var held=new FileStream(PathOf(@"资料\运行锁"),FileMode.OpenOrCreate,FileAccess.Write,FileShare.None,1,FileOptions.DeleteOnClose)){
                Launch();
            }
        }catch(IOException){MessageBox.Show("请检查阿木客服是否已经打开，或将整个文件夹复制到可写入的位置。","阿木客服");}
         catch(Exception ex){MessageBox.Show(ex.Message,"阿木客服");}
    }
    [MethodImpl(MethodImplOptions.NoInlining)] static void Launch(){Application.Run(new Window());}
}
class Window:Form {
    readonly WebView2 view=new WebView2();
    Process child;
    StreamWriter wire;
    readonly JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=40000000};
    bool ending,closed;
    public Window(){
        Text="阿木客服";Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition=FormStartPosition.CenterScreen;
        var r=Screen.PrimaryScreen.WorkingArea;
        Width=Math.Min(1480,(int)(r.Width*.93)); Height=Math.Min(960,(int)(r.Height*.91));
        MinimumSize=new Size(Math.Min(900,r.Width),Math.Min(575,r.Height));
        view.Dock=DockStyle.Fill;Controls.Add(view);
        Shown+=Ready;
        FormClosing+=Shutdown;
        FormClosed+=(s,e)=>{closed=true;if(wire!=null)wire.Dispose();if(child!=null)child.Dispose();};
    }
    async void Shutdown(object sender,FormClosingEventArgs e){
        if(ending||view.CoreWebView2==null)return;
        e.Cancel=true;
        if(closed)return;
        closed=true;
        try{
            if(await view.CoreWebView2.ExecuteScriptAsync("typeof flush==='function'?(flush(),true):false")=="true")await Task.Delay(130);
        }catch{}
        ending=true;Close();
    }
    async void Ready(object sender,EventArgs e){
        try{
            var psi=new ProcessStartInfo(Start.PathOf(@"运行库\python.exe"),"-I -B -X utf8 程序\\core.py"){
                CreateNoWindow=true,UseShellExecute=false,WorkingDirectory=Start.Root,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,
                StandardOutputEncoding=new UTF8Encoding(false),StandardErrorEncoding=new UTF8Encoding(false)};
            child=new Process{StartInfo=psi,EnableRaisingEvents=true};
            child.OutputDataReceived+=(s,d)=>{
                if(!String.IsNullOrEmpty(d.Data)&&!IsDisposed)
                    BeginInvoke(new Action(()=>{if(view.CoreWebView2!=null)view.CoreWebView2.PostWebMessageAsJson(d.Data);}));
            };
            child.Exited+=(s,a)=>{if(!closed&&!IsDisposed)BeginInvoke(new Action(()=>{if(!closed){MessageBox.Show("本地数据服务已停止。请检查文件是否完整、资料目录是否可写。","阿木客服");Close();}}));};
            child.Start();
            wire=new StreamWriter(child.StandardInput.BaseStream,new UTF8Encoding(false)){AutoFlush=true};
            child.BeginOutputReadLine();child.BeginErrorReadLine();
            var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Path.GetTempPath(),"AmuDeskView","v1"));
            await view.EnsureCoreWebView2Async(env);
            var w=view.CoreWebView2;
            w.Settings.AreDevToolsEnabled=false;
            w.Settings.AreDefaultContextMenusEnabled=false;
            w.Settings.IsPasswordAutosaveEnabled=false;
            w.Settings.IsGeneralAutofillEnabled=false;
            w.Settings.AreHostObjectsAllowed=false;
            w.NewWindowRequested+=(s,a)=>{a.Handled=true;};
            bool first=true;
            w.NavigationStarting+=(s,a)=>{
                if(!first||!a.Uri.StartsWith("data:text/html",StringComparison.OrdinalIgnoreCase))a.Cancel=true;
                first=false;
            };
            w.PermissionRequested+=(s,a)=>{a.State=CoreWebView2PermissionState.Deny;};
            w.WebMessageReceived+=Message;
            string html=File.ReadAllText(Start.PathOf(@"程序\index.html"),Encoding.UTF8);
            string logo=Start.PathOf(@"界面组件\brand.png");
            if(File.Exists(logo)){
                string imageData=Convert.ToBase64String(File.ReadAllBytes(logo));
                html=html.Replace("<!--brand-->","<img alt=\"阿木客服\" src=\"data:image/png;base64,"+imageData+"\">");
            }
            w.NavigateToString(html);
            view.Focus();
        }catch(WebView2RuntimeNotFoundException){
            MessageBox.Show("此电脑缺少 Microsoft Edge WebView2 Runtime。请安装微软官方 Evergreen WebView2 运行时，再启动阿木客服。","阿木客服");Close();
        }catch(Exception ex){MessageBox.Show(ex.Message,"阿木客服");Close();}
    }
    void Message(object sender,CoreWebView2WebMessageReceivedEventArgs e){
        if(e.Source!="about:blank")return;
        object id=0;
        try{
            var obj=json.Deserialize<Dictionary<string,object>>(e.WebMessageAsJson);
            id=obj["id"];
            var op=(string)obj["op"];
            if(op=="clipboard"||op=="shortcut"){
                if(op=="shortcut") Start.Shortcut();
                else Clipboard.SetText((string)((Dictionary<string,object>)obj["p"])["text"]);
                view.CoreWebView2.PostWebMessageAsJson(json.Serialize(new {id=id,value=true}));
            }else wire.WriteLine(json.Serialize(obj));
        }catch{
            view.CoreWebView2.PostWebMessageAsJson(json.Serialize(new {id=id,error="操作未完成，请检查窗口和剪贴板后重试。"}));
        }
    }
}
