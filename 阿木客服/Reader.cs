// A separate, muted WebView for exactly one selected work. No bridge to the
// customer database is exposed to remote documents. The desktop owns stdin.
using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using System.Collections.Generic;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Drawing;

class Reader : Form {
    [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    readonly WebView2 web = new WebView2();
    readonly Label banner = new Label();
    readonly JavaScriptSerializer json = new JavaScriptSerializer {MaxJsonLength = 12000000};
    readonly StreamReader input = new StreamReader(Console.OpenStandardInput(),Encoding.UTF8);
    readonly StreamWriter output = new StreamWriter(Console.OpenStandardOutput(),new UTF8Encoding(false)){AutoFlush=true};
    string host;
    bool Allowed(string value) {
        Uri uri;
        return Uri.TryCreate(value,UriKind.Absolute,out uri) && uri.Scheme=="https" &&
            uri.IsDefaultPort && uri.Host==host && uri.UserInfo=="";
    }
    [STAThread] static void Main(){
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.Run(new Reader());
    }
    public Reader() {
        Text="阿木客服 · 浏览器";
        StartPosition=FormStartPosition.WindowsDefaultLocation;
        Size=new Size(Math.Min(Screen.PrimaryScreen.WorkingArea.Width,1160),Math.Min(Screen.PrimaryScreen.WorkingArea.Height,800));
        MinimumSize=new Size(720,500);
        banner.Dock=DockStyle.Top;
        banner.Height=48;banner.Padding=new Padding(16,0,8,0);
        banner.TextAlign=ContentAlignment.MiddleLeft;
        banner.ForeColor=Color.FromArgb(15,88,70);banner.BackColor=Color.FromArgb(230,245,239);
        banner.Font=new Font("Microsoft YaHei UI",10);
        banner.Text="正在打开作品…";
        web.Dock=DockStyle.Fill;Controls.Add(web);Controls.Add(banner);
        Shown+=Run;
    }
    async void Run(object sender,EventArgs args){
        try {
            var spec=json.Deserialize<Dictionary<string,string>>(await input.ReadLineAsync());
            host=spec["platform"]=="dy"?"www.douyin.com":"www.xiaohongshu.com";
            if(!Allowed(spec["url"]))throw new ArgumentException();
            Text="阿木客服 · "+(spec["platform"]=="dy"?"抖音":"小红书")+" · "+spec["item"];
            var source=File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"..\程序\scan.js"),Encoding.UTF8);
            var job=json.Serialize(new { platform=spec["platform"],item=spec["item"] });
            var data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"AmuDesk","WebProfile");
            var env=await CoreWebView2Environment.CreateAsync(null,data);
            await web.EnsureCoreWebView2Async(env);
            var view=web.CoreWebView2;
            view.Settings.IsWebMessageEnabled=false;view.Settings.AreHostObjectsAllowed=false;
            view.Settings.IsPasswordAutosaveEnabled=false;view.Settings.IsGeneralAutofillEnabled=false;
            view.Settings.AreDevToolsEnabled=false;view.Settings.AreBrowserAcceleratorKeysEnabled=false;
            view.IsMuted=true;
            view.NewWindowRequested+=(s,e)=>{e.Handled=true;};
            view.DownloadStarting+=(s,e)=>{e.Cancel=true;};
            view.PermissionRequested+=(s,e)=>{e.State=CoreWebView2PermissionState.Deny;};
            view.NavigationStarting+=(s,e)=>{if(!Allowed(e.Uri))e.Cancel=true;};
            view.Navigate(spec["url"]);
            for(;;){
                var line=await input.ReadLineAsync();
                if(line==null || IsDisposed)break;
                var state=json.Deserialize<Dictionary<string,object>>(line);
                banner.Text=host+"     "+(string)state["message"]+"    ·    关闭此窗口可停止，已读评论会保留";
                string result=null;
                if(Allowed(view.Source)){
                    var expr="("+source+"\n)("+job+","+json.Serialize(new {opened=(bool)state["opened"],cooldown=(bool)state["cooldown"],skip=(int)state["skip"]})+")";
                    result=await view.ExecuteScriptAsync(expr);
                }
                if(result==null || result=="null")result="{\"status\":\"loading\"}";
                output.WriteLine(result);
            }
        } catch {try{output.WriteLine("{\"status\":\"error\"}");}catch{}}
        finally{if(!IsDisposed)Close();}
    }
}
