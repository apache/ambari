#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements.  See the NOTICE file
distributed with this work for additional information
regarding copyright ownership.  The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

"""

from contextlib import nullcontext
import hashlib
import json
import os
import re
from urllib.parse import unquote, urlsplit

from resource_management.core import shell, sudo
from resource_management.core.exceptions import ComponentIsNotRunning, Fail
from resource_management.core.logger import Logger
from resource_management.core.resources import Directory
from resource_management.core.resources.system import Execute, File
from resource_management.core.signal_utils import TerminateStrategy
from resource_management.core.source import Template, InlineTemplate
from resource_management.libraries import XmlConfig
from resource_management.libraries.functions import StackFeature
from resource_management.libraries.functions import stack_select
from resource_management.libraries.functions.default import default
from resource_management.libraries.functions.format import format
from resource_management.libraries.functions.generate_logfeeder_input_config import (
  generate_logfeeder_input_config,
)
from resource_management.libraries.functions.stack_features import check_stack_feature
from resource_management.libraries.functions.version import format_stack_version
from resource_management.libraries.functions.private_kerberos_cache import (
  PrivateKerberosCache,
)
from resource_management.libraries.script.script import Script

from zeppelin_process import (
  read_or_discover_zeppelin_process,
  start_zeppelin,
  stop_zeppelin,
)


_LEGACY_LOCAL_USER_DIGESTS = frozenset(
  (
    "0051e9a0197704a027623c2376b1758a2519a3f5a0b67a507144d7cb10bbc961",
    "e406380da87579e67e29e7d19a0c7aae1f73630774c5f4c0953bf709284e85a9",
    "78f23667e87d9f7fe5e5da4e80411a81f4477f8bb9b5bfdb2536c0145181bbb0",
    "7053e375d3d158c3899072fce62a53b7050f2052352957d3e691456d17edd12f",
  )
)


def validate_shiro_ini_content(content):
  if not isinstance(content, str) or not content.strip():
    raise Fail("Zeppelin Shiro configuration must not be empty")
  if "\x00" in content:
    raise Fail("Zeppelin Shiro configuration contains a NUL character")

  section = None
  catch_all = None
  for raw_line in content.splitlines():
    line = raw_line.strip()
    if not line or line.startswith(("#", ";")):
      continue
    if line.startswith("[") and line.endswith("]"):
      section = line[1:-1].strip().lower()
      continue
    if section == "users" and "=" in line:
      normalized = re.sub(r"\s+", "", line)
      digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
      if digest in _LEGACY_LOCAL_USER_DIGESTS:
        raise Fail(
          "Remove the insecure packaged Zeppelin local accounts before startup"
        )
    if section == "urls" and "=" in line:
      path, rule = line.split("=", 1)
      if path.strip() == "/**":
        catch_all = rule.strip()

  if catch_all is None:
    raise Fail("Zeppelin Shiro configuration must define a /** authentication rule")
  filters = {
    item.strip().split("[", 1)[0]
    for item in catch_all.split(",")
    if item.strip()
  }
  if "anon" in filters or "authc" not in filters:
    raise Fail("Zeppelin Shiro /** rule must require authc and must not allow anon")
  return content


DEFAULT_INTERPRETER_REPOSITORY = "/var/lib/zeppelin/local-repo"


def prepare_interpreter_repository(params):
  if getattr(params, "stack_version_formatted", None) != "3.6.0":
    return
  path = params.config["configurations"]["zeppelin-site"].get("zeppelin.interpreter.localRepo")
  if path != DEFAULT_INTERPRETER_REPOSITORY:
    return
  if os.path.realpath(path) != path or (os.path.lexists(path) and not os.path.isdir(path)):
    raise Fail("Zeppelin interpreter repository must be a real directory")
  Directory(
    path,
    owner=params.zeppelin_user,
    group=params.zeppelin_group,
    mode=0o750,
    create_parents=True,
  )


def local_interpreter_directory(params):
  configured = params.config.get("configurations", {}).get("zeppelin-site", {}).get(
    "zeppelin.config.fs.dir"
  )
  if not isinstance(configured, str) or not configured.lower().startswith("file:"):
    return None
  try:
    uri = urlsplit(configured)
  except ValueError as error:
    raise Fail("Zeppelin local config storage requires a valid file URI") from error
  if (
    not configured.startswith("file://")
    or uri.netloc
    or uri.query
    or uri.fragment
  ):
    raise Fail("Zeppelin local config storage requires file:///absolute/directory")
  path = unquote(uri.path)
  if not os.path.isabs(path) or any(character in path for character in ("\x00", "\n", "\r")):
    raise Fail("Zeppelin local config storage requires an absolute directory")
  path = os.path.normpath(path)
  protected = {"/", "/etc", "/usr", "/var", "/var/lib", "/opt", "/tmp", "/home", "/run", "/var/run", "/bin", "/sbin", "/lib", "/lib64"}
  if (
    os.path.realpath(path) in protected
    or os.path.realpath(path) == os.path.realpath(params.zeppelin_conf_dir)
    or os.path.islink(path)
    or (os.path.lexists(path) and not os.path.isdir(path))
  ):
    raise Fail("Zeppelin local config storage must be a dedicated real state directory")
  return path


def read_interpreter_configuration(path):
  try:
    result = json.loads(sudo.read_file(path))
  except (TypeError, ValueError) as error:
    raise Fail("Zeppelin interpreter configuration must contain valid JSON") from error
  if (
    not isinstance(result, dict)
    or not isinstance(result.get("interpreterSettings"), dict)
    or any(not isinstance(setting, dict) or not isinstance(setting.get("properties"), dict)
           for setting in result["interpreterSettings"].values())
  ):
    raise Fail("Zeppelin interpreter configuration requires an interpreterSettings object")
  return result


class ZeppelinServer(Script):
  def install(self, env):
    import params

    env.set_params(params)
    self.install_packages(env)

    self.create_zeppelin_log_dir(env)

    if params.spark_version:
      Logger.info(f"Detected Spark {params.spark_version} at {params.spark_home}")

  def create_zeppelin_dir(self, params):
    params.HdfsResource(
      format("/user/{zeppelin_user}"),
      type="directory",
      action="create_on_execute",
      owner=params.zeppelin_user,
      recursive_chown=True,
      recursive_chmod=True,
    )
    params.HdfsResource(
      format("/user/{zeppelin_user}/test"),
      type="directory",
      action="create_on_execute",
      owner=params.zeppelin_user,
      recursive_chown=True,
      recursive_chmod=True,
    )
    params.HdfsResource(
      format("/apps/zeppelin"),
      type="directory",
      action="create_on_execute",
      owner=params.zeppelin_user,
      recursive_chown=True,
      recursive_chmod=True,
    )

    params.HdfsResource(None, action="execute")

  def create_zeppelin_log_dir(self, env):
    import params

    env.set_params(params)
    Directory(
      [params.zeppelin_log_dir],
      owner=params.zeppelin_user,
      group=params.zeppelin_group,
      cd_access="a",
      create_parents=True,
      mode=0o750,
    )

  def create_zeppelin_hdfs_conf_dir(self, env):
    import params

    env.set_params(params)
    Directory(
      [params.external_dependency_conf],
      owner="root",
      group=params.zeppelin_group,
      cd_access="a",
      create_parents=True,
      mode=0o750,
    )

  def configure(self, env):
    import params
    import status_params

    env.set_params(params)
    env.set_params(status_params)
    self.create_zeppelin_log_dir(env)

    # The package owns zeppelin_home; Ambari only owns runtime state.
    Directory(
      params.zeppelin_pid_dir,
      owner=params.zeppelin_user,
      group=params.zeppelin_group,
      cd_access="a",
      create_parents=True,
      mode=0o750,
    )
    Directory(
      params.zeppelin_conf_dir,
      owner="root",
      group=params.zeppelin_group,
      create_parents=True,
      mode=0o750,
    )

    XmlConfig(
      "zeppelin-site.xml",
      conf_dir=params.zeppelin_conf_dir,
      configurations=params.config["configurations"]["zeppelin-site"],
      owner="root",
      group=params.zeppelin_group,
      mode=0o640,
    )
    # write out zeppelin-env.sh
    env_content = InlineTemplate(params.zeppelin_env_content)
    File(
      format("{params.zeppelin_conf_dir}/zeppelin-env.sh"),
      content=env_content,
      owner="root",
      group=params.zeppelin_group,
      mode=0o640,
    )

    # write out shiro.ini
    validate_shiro_ini_content(params.shiro_ini_content)
    shiro_ini_content = InlineTemplate(params.shiro_ini_content)
    File(
      format("{params.zeppelin_conf_dir}/shiro.ini"),
      content=shiro_ini_content,
      owner="root",
      group=params.zeppelin_group,
      mode=0o640,
    )

    # write out log4j.properties
    File(
      format("{params.zeppelin_conf_dir}/log4j.properties"),
      content=params.log4j_properties_content,
      owner="root",
      group=params.zeppelin_group,
      mode=0o644,
    )

    self.create_zeppelin_hdfs_conf_dir(env)

    generate_logfeeder_input_config(
      "zeppelin", Template("input.config-zeppelin.json.j2", extra_imports=[default])
    )

    if len(params.hbase_master_hosts) > 0 and params.is_hbase_installed:
      # copy hbase-site.xml
      XmlConfig(
        "hbase-site.xml",
        conf_dir=params.external_dependency_conf,
        configurations=params.config["configurations"]["hbase-site"],
        configuration_attributes=params.config["configurationAttributes"]["hbase-site"],
        owner=params.zeppelin_user,
        group=params.zeppelin_group,
        mode=0o644,
      )

      XmlConfig(
        "hdfs-site.xml",
        conf_dir=params.external_dependency_conf,
        configurations=params.config["configurations"]["hdfs-site"],
        configuration_attributes=params.config["configurationAttributes"]["hdfs-site"],
        owner=params.zeppelin_user,
        group=params.zeppelin_group,
        mode=0o644,
      )

      XmlConfig(
        "core-site.xml",
        conf_dir=params.external_dependency_conf,
        configurations=params.config["configurations"]["core-site"],
        configuration_attributes=params.config["configurationAttributes"]["core-site"],
        owner=params.zeppelin_user,
        group=params.zeppelin_group,
        mode=0o644,
        xml_include_file=params.mount_table_xml_inclusion_file_full_path,
      )

      if params.mount_table_content:
        File(
          params.mount_table_xml_inclusion_file_full_path,
          owner=params.zeppelin_user,
          group=params.zeppelin_group,
          content=params.mount_table_content,
          mode=0o644,
        )

  def check_and_copy_notebook_in_hdfs(self, params):
    notebook_dir = params.zeppelin_notebook_dir
    if notebook_dir.startswith("/") or "://" in notebook_dir:
      notebook_directory = notebook_dir
    else:
      notebook_directory = "/user/" + format("{zeppelin_user}") + "/" + notebook_dir

    if not self.is_hdfs_directory(notebook_directory, params.zeppelin_user):
      params.HdfsResource(
        notebook_directory,
        type="directory",
        action="create_on_execute",
        owner=params.zeppelin_user,
        recursive_chown=True,
        recursive_chmod=True,
      )

      params.HdfsResource(
        notebook_directory,
        type="directory",
        action="create_on_execute",
        source=params.local_notebook_dir,
        owner=params.zeppelin_user,
        recursive_chown=True,
        recursive_chmod=True,
      )
      params.HdfsResource(None, action="execute")

  def stop(self, env, upgrade_type=None):
    import params

    self.create_zeppelin_log_dir(env)
    stop_zeppelin(
      params.zeppelin_pid_file,
      params.zeppelin_user,
      params.zeppelin_group,
    )

  def start(self, env, upgrade_type=None):
    import params
    self.configure(env)
    prepare_interpreter_repository(params)

    Directory(
      params.local_notebook_dir,
      owner=params.zeppelin_user,
      group=params.zeppelin_group,
      create_parents=True,
      mode=0o750,
    )

    if (
      "zeppelin.notebook.storage" in params.config["configurations"]["zeppelin-site"]
      and params.config["configurations"]["zeppelin-site"]["zeppelin.notebook.storage"]
      == "org.apache.zeppelin.notebook.repo.FileSystemNotebookRepo"
    ):
      self.check_and_copy_notebook_in_hdfs(params)

    self.create_zeppelin_dir(params)

    if params.conf_stored_in_hdfs:
      if not self.is_hdfs_directory(
        self.get_zeppelin_conf_fs_directory(params), params.zeppelin_user
      ):
        # hdfs dfs -mkdir {zeppelin's conf directory}
        params.HdfsResource(
          self.get_zeppelin_conf_fs_directory(params),
          type="directory",
          action="create_on_execute",
          owner=params.zeppelin_user,
          recursive_chown=True,
          recursive_chmod=True,
        )
        params.HdfsResource(None, action="execute")

    if not os.path.exists(self.interpreter_config_path(params)):
      self.create_interpreter_json()

    if params.zeppelin_interpreter_config_upgrade:
      self.reset_interpreter_settings(upgrade_type)
      self.update_zeppelin_interpreter()

    identity = start_zeppelin(
      params.zeppelin_daemon,
      params.zeppelin_conf_dir,
      params.zeppelin_pid_file,
      params.zeppelin_user,
      params.zeppelin_group,
      params.java64_home,
    )
    Logger.info(f"Zeppelin Server started with pid {identity.pid}")

  def status(self, env):
    import status_params

    env.set_params(status_params)

    identity = read_or_discover_zeppelin_process(
      status_params.zeppelin_pid_file,
      status_params.zeppelin_user,
      status_params.zeppelin_group,
    )
    if identity is None:
      raise ComponentIsNotRunning("Zeppelin Server is not running")

  def reset_interpreter_settings(self, upgrade_type):
    import json
    import interpreter_json_template

    interpreter_json_template = json.loads(interpreter_json_template.template)[
      "interpreterSettings"
    ]
    config_data = self.get_interpreter_settings()
    interpreter_settings = config_data["interpreterSettings"]

    if upgrade_type is not None:
      current_interpreters_keys = list(interpreter_settings.keys())
      for key in current_interpreters_keys:
        interpreter_data = interpreter_settings[key]
        if interpreter_data["name"] == "sh" and interpreter_data["group"] == "sh":
          del interpreter_settings[key]

    for setting_key in interpreter_json_template.keys():
      if setting_key not in interpreter_settings:
        interpreter_settings[setting_key] = interpreter_json_template[setting_key]
      else:
        templateGroups = interpreter_json_template[setting_key]["interpreterGroup"]
        groups = interpreter_settings[setting_key]["interpreterGroup"]

        templateProperties = interpreter_json_template[setting_key]["properties"]
        properties = interpreter_settings[setting_key]["properties"]

        templateOptions = interpreter_json_template[setting_key]["option"]
        options = interpreter_settings[setting_key]["option"]

        # search for difference in groups from current interpreter and template interpreter
        # if any group exists in template but doesn't exist in current interpreter, it will be added
        group_names = []
        for group in groups:
          group_names.append(group["name"])

        for template_group in templateGroups:
          if not template_group["name"] in group_names:
            groups.append(template_group)

        # search for difference in properties from current interpreter and template interpreter
        # if any property exists in template but doesn't exist in current interpreter, it will be added
        for template_property in templateProperties:
          if not template_property in properties:
            properties[template_property] = templateProperties[template_property]

        # search for difference in options from current interpreter and template interpreter
        # if any option exists in template but doesn't exist in current interpreter, it will be added
        for template_option in templateOptions:
          if not template_option in options:
            options[template_option] = templateOptions[template_option]

    self.set_interpreter_settings(config_data)

  def pre_upgrade_restart(self, env, upgrade_type=None):
    Logger.info("Executing Stack Upgrade pre-restart")
    import params

    env.set_params(params)

    if params.version and check_stack_feature(
      StackFeature.ROLLING_UPGRADE, format_stack_version(params.version)
    ):
      stack_select.select_packages(params.version)

  def get_zeppelin_conf_fs_directory(self, params):
    hdfs_interpreter_config = params.config["configurations"]["zeppelin-site"][
      "zeppelin.config.fs.dir"
    ]

    # if it doesn't start from "/" or doesn't contains "://" as in hdfs://, file://, etc then make it a absolute path
    if not (
      hdfs_interpreter_config.startswith("/") or "://" in hdfs_interpreter_config
    ):
      hdfs_interpreter_config = (
        "/user/" + format("{zeppelin_user}") + "/" + hdfs_interpreter_config
      )

    return hdfs_interpreter_config

  def get_zeppelin_conf_fs(self, params):
    return self.get_zeppelin_conf_fs_directory(params) + "/interpreter.json"

  def interpreter_config_path(self, params, prepare=False):
    directory = local_interpreter_directory(params)
    local = directory is not None
    if not local:
      directory = params.zeppelin_conf_dir
    path = os.path.join(directory, "interpreter.json")
    if local and os.path.islink(path):
      raise Fail("Zeppelin local interpreter configuration must not be a symbolic link")
    if directory is not None:
      if local and prepare:
        Directory(
          directory,
          owner=params.zeppelin_user,
          group=params.zeppelin_group,
          mode=0o750,
          create_parents=True,
        )
    return path

  def call_hdfs(self, params, arguments, as_user):
    cache_context = nullcontext(None)
    if params.security_enabled:
      if not all(
        str(value or "").strip()
        for value in (
          params.kinit_path_local,
          params.zeppelin_kerberos_keytab,
          params.zeppelin_kerberos_principal,
        )
      ):
        raise Fail(
          "Secure Zeppelin HDFS operations require a service principal and keytab"
        )
      cache_context = PrivateKerberosCache(
        as_user,
        params.zeppelin_group,
        prefix="ambari-zeppelin-hdfs-",
      )

    with cache_context as kerberos_cache:
      environment = None
      if kerberos_cache is not None:
        kerberos_cache.kinit(
          params.kinit_path_local,
          params.zeppelin_kerberos_keytab,
          params.zeppelin_kerberos_principal,
          timeout=30,
        )
        environment = kerberos_cache.environment
      return shell.call(
        (
          os.path.join(params.hadoop_bin_dir, "hdfs"),
          "--config",
          params.hadoop_conf_dir,
          "dfs",
          *arguments,
        ),
        user=as_user,
        env=environment,
        timeout=30,
        timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
      )

  def is_hdfs_directory(self, path, as_user):
    import params

    return self.call_hdfs(params, ("-test", "-d", path), as_user)[0] == 0

  def is_nonempty_hdfs_file(self, path, as_user):
    import params

    if self.call_hdfs(params, ("-test", "-f", path), as_user)[0] != 0:
      return False
    return self.call_hdfs(params, ("-test", "-z", path), as_user)[0] != 0

  def load_interpreter_from_hdfs(self, params):
    if params.conf_stored_in_hdfs:
      zeppelin_conf_fs = self.get_zeppelin_conf_fs(params)

      if self.is_nonempty_hdfs_file(zeppelin_conf_fs, params.zeppelin_user):
        return_code, content = self.call_hdfs(
          params, ("-cat", zeppelin_conf_fs), params.zeppelin_user
        )
        if return_code != 0:
          raise Fail("Could not read Zeppelin interpreter configuration from HDFS")
        interpreter_config = os.path.join(params.zeppelin_conf_dir, "interpreter.json")
        File(
          interpreter_config,
          owner=params.zeppelin_user,
          group=params.zeppelin_group,
          mode=0o640,
          content=content,
        )
        return True
    return False

  def get_interpreter_settings(self):
    import params
    import json

    self.load_interpreter_from_hdfs(params)
    return read_interpreter_configuration(self.interpreter_config_path(params))

  def set_interpreter_settings(self, config_data):
    import params
    import json

    interpreter_config = self.interpreter_config_path(params, prepare=True)
    File(
      interpreter_config,
      group=params.zeppelin_group,
      owner=params.zeppelin_user,
      mode=0o640,
      content=json.dumps(config_data, indent=2),
    )

    if params.conf_stored_in_hdfs:
      # delete file from HDFS, as the `replace_existing_files` logic checks length of file which can remain same.
      params.HdfsResource(
        self.get_zeppelin_conf_fs(params), type="file", action="delete_on_execute"
      )

      # recreate file in HDFS from LocalFS
      params.HdfsResource(
        self.get_zeppelin_conf_fs(params),
        type="file",
        action="create_on_execute",
        source=interpreter_config,
        owner=params.zeppelin_user,
        recursive_chown=True,
        recursive_chmod=True,
        replace_existing_files=True,
      )
      params.HdfsResource(None, action="execute")

  def update_kerberos_properties(self):
    import params

    config_data = self.get_interpreter_settings()
    interpreter_settings = config_data["interpreterSettings"]
    for interpreter_setting in interpreter_settings:
      interpreter = interpreter_settings[interpreter_setting]
      if interpreter["group"] == "livy":
        if (
          params.security_enabled
          and params.zeppelin_kerberos_principal
          and params.zeppelin_kerberos_keytab
        ):
          self.storePropertyToInterpreter(
            interpreter,
            "zeppelin.livy.principal",
            "string",
            params.zeppelin_kerberos_principal,
          )
          self.storePropertyToInterpreter(
            interpreter,
            "zeppelin.livy.keytab",
            "string",
            params.zeppelin_kerberos_keytab,
          )
        else:
          self.storePropertyToInterpreter(
            interpreter, "zeppelin.livy.principal", "string", ""
          )
          self.storePropertyToInterpreter(
            interpreter, "zeppelin.livy.keytab", "string", ""
          )
      elif interpreter["group"] == "spark":
        if (
          params.security_enabled
          and params.zeppelin_kerberos_principal
          and params.zeppelin_kerberos_keytab
        ):
          self.storePropertyToInterpreter(
            interpreter,
            "spark.yarn.principal",
            "string",
            params.zeppelin_kerberos_principal,
          )
          self.storePropertyToInterpreter(
            interpreter, "spark.yarn.keytab", "string", params.zeppelin_kerberos_keytab
          )
        else:
          self.storePropertyToInterpreter(
            interpreter, "spark.yarn.principal", "string", ""
          )
          self.storePropertyToInterpreter(
            interpreter, "spark.yarn.keytab", "string", ""
          )
      elif interpreter["group"] == "jdbc":
        if (
          params.security_enabled
          and params.zeppelin_kerberos_principal
          and params.zeppelin_kerberos_keytab
        ):
          self.storePropertyToInterpreter(
            interpreter, "zeppelin.jdbc.auth.type", "string", "KERBEROS"
          )
          self.storePropertyToInterpreter(
            interpreter,
            "zeppelin.jdbc.principal",
            "string",
            params.zeppelin_kerberos_principal,
          )
          self.storePropertyToInterpreter(
            interpreter,
            "zeppelin.jdbc.keytab.location",
            "string",
            params.zeppelin_kerberos_keytab,
          )
          if (
            params.zookeeper_znode_parent
            and params.hbase_zookeeper_quorum
            and "phoenix.url" in interpreter["properties"]
            and "value" in interpreter["properties"]["phoenix.url"]
            and params.zookeeper_znode_parent
            not in interpreter["properties"]["phoenix.url"]["value"]
          ):
            self.storePropertyToInterpreter(
              interpreter,
              "phoenix.url",
              "string",
              "jdbc:phoenix:"
              + params.hbase_zookeeper_quorum
              + ":"
              + params.zookeeper_znode_parent,
            )
        else:
          self.storePropertyToInterpreter(
            interpreter, "zeppelin.jdbc.auth.type", "string", "SIMPLE"
          )
          self.storePropertyToInterpreter(
            interpreter, "zeppelin.jdbc.principal", "string", ""
          )
          self.storePropertyToInterpreter(
            interpreter, "zeppelin.jdbc.keytab.location", "string", ""
          )

    self.set_interpreter_settings(config_data)

  def update_zeppelin_interpreter(self):
    import params

    config_data = self.get_interpreter_settings()
    interpreter_settings = config_data["interpreterSettings"]

    exclude_interpreter_autoconfig_list = []
    exclude_interpreter_property_groups_map = {}

    if params.exclude_interpreter_autoconfig:
      excluded_interpreters = params.exclude_interpreter_autoconfig.strip().split(";")
      for interpreter in excluded_interpreters:
        if interpreter and interpreter.strip():
          splitted_line = interpreter.split("(")
          interpreter_name = splitted_line[0].strip()
          exclude_interpreter_autoconfig_list.append(interpreter_name)
          if len(splitted_line) > 1:
            property_groups_list = splitted_line[1].replace(")", "").strip().split(",")
            if len(property_groups_list) > 0 and property_groups_list[0]:
              exclude_interpreter_property_groups_map[interpreter_name] = (
                property_groups_list
              )

    if params.zeppelin_interpreter:
      settings_to_delete = []
      for settings_key, interpreter in interpreter_settings.items():
        if interpreter["group"] not in params.zeppelin_interpreter:
          settings_to_delete.append(settings_key)

      for key in settings_to_delete:
        del interpreter_settings[key]

    hive_interactive_properties_key = "hive_interactive"
    for setting_key in list(interpreter_settings.keys()):
      interpreter = interpreter_settings[setting_key]
      if (
        interpreter["group"] == "jdbc"
        and interpreter["name"] == "jdbc"
        and (
          "jdbc" not in exclude_interpreter_autoconfig_list
          or "jdbc" in exclude_interpreter_property_groups_map.keys()
        )
      ):
        interpreter["dependencies"] = []
        jdbc_property_groups = []
        if "jdbc" in exclude_interpreter_property_groups_map.keys():
          jdbc_property_groups = exclude_interpreter_property_groups_map.get("jdbc")
        if not params.hive_server_host and params.hive_server_interactive_hosts:
          hive_interactive_properties_key = "hive"

        if params.hive_server_host and "hive-server" not in jdbc_property_groups:
          self.storePropertyToInterpreter(
            interpreter, "hive.driver", "string", "org.apache.hive.jdbc.HiveDriver"
          )
          self.storePropertyToInterpreter(interpreter, "hive.user", "string", "hive")
          self.storePropertyToInterpreter(interpreter, "hive.password", "string", "")
          self.storePropertyToInterpreter(
            interpreter, "hive.proxy.user.property", "string", "hive.server2.proxy.user"
          )
          if params.hive_server2_support_dynamic_service_discovery:
            self.storePropertyToInterpreter(
              interpreter,
              "hive.url",
              "string",
              "jdbc:hive2://"
              + params.hive_zookeeper_quorum
              + "/;"
              + "serviceDiscoveryMode="
              + params.discovery_mode
              + ";zooKeeperNamespace="
              + params.hive_zookeeper_namespace,
            )
          else:
            self.storePropertyToInterpreter(
              interpreter,
              "hive.url",
              "string",
              "jdbc:hive2://" + params.hive_server_host + ":" + params.hive_server_port,
            )
          if "hive.splitQueries" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "hive.splitQueries", "string", "true"
            )

        if (
          params.hive_server_interactive_hosts
          and "hive-interactive" not in jdbc_property_groups
        ):
          self.storePropertyToInterpreter(
            interpreter,
            hive_interactive_properties_key + ".driver",
            "string",
            "org.apache.hive.jdbc.HiveDriver",
          )
          self.storePropertyToInterpreter(
            interpreter, hive_interactive_properties_key + ".user", "string", "hive"
          )
          self.storePropertyToInterpreter(
            interpreter, hive_interactive_properties_key + ".password", "string", ""
          )
          self.storePropertyToInterpreter(
            interpreter,
            hive_interactive_properties_key + ".proxy.user.property",
            "string",
            "hive.server2.proxy.user",
          )
          if params.hive_server2_support_dynamic_service_discovery:
            self.storePropertyToInterpreter(
              interpreter,
              hive_interactive_properties_key + ".url",
              "string",
              "jdbc:hive2://"
              + params.hive_zookeeper_quorum
              + "/;"
              + "serviceDiscoveryMode="
              + params.discovery_mode
              + ";zooKeeperNamespace="
              + params.hive_interactive_zookeeper_namespace,
            )
          else:
            self.storePropertyToInterpreter(
              interpreter,
              hive_interactive_properties_key + ".url",
              "string",
              "jdbc:hive2://"
              + params.hive_server_interactive_hosts
              + ":"
              + params.hive_server_port,
            )
          if (
            hive_interactive_properties_key + ".splitQueries"
            not in interpreter["properties"]
          ):
            self.storePropertyToInterpreter(
              interpreter,
              hive_interactive_properties_key + ".splitQueries",
              "string",
              "true",
            )

        if params.spark2_thrift_server_hosts and "spark2" not in jdbc_property_groups:
          self.storePropertyToInterpreter(
            interpreter,
            "spark2.driver",
            "string",
            "org.apache.spark-project.org.apache.hive.jdbc.HiveDriver",
          )
          self.storePropertyToInterpreter(interpreter, "spark2.user", "string", "hive")
          self.storePropertyToInterpreter(interpreter, "spark2.password", "string", "")
          self.storePropertyToInterpreter(
            interpreter,
            "spark2.proxy.user.property",
            "string",
            "hive.server2.proxy.user",
          )
          self.storePropertyToInterpreter(
            interpreter,
            "spark2.url",
            "string",
            "jdbc:hive2://"
            + params.spark2_thrift_server_hosts
            + ":"
            + params.spark2_hive_thrift_port
            + "/",
          )

          if params.spark2_hive_principal:
            self.storePropertyToInterpreter(
              interpreter,
              "spark2.url",
              "string",
              ";principal=" + params.spark2_hive_principal,
              "add",
            )
          if params.spark2_transport_mode:
            self.storePropertyToInterpreter(
              interpreter,
              "spark2.url",
              "string",
              ";transportMode=" + params.spark2_transport_mode,
              "add",
            )
          if params.spark2_http_path:
            self.storePropertyToInterpreter(
              interpreter,
              "spark2.url",
              "string",
              ";httpPath=" + params.spark2_http_path,
              "add",
            )
          if params.spark2_ssl:
            self.storePropertyToInterpreter(
              interpreter, "spark2.url", "string", ";ssl=true", "add"
            )
          if "spark2.splitQueries" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "spark2.splitQueries", "string", "true"
            )

        if (
          params.zookeeper_znode_parent
          and params.hbase_zookeeper_quorum
          and "hbase" not in jdbc_property_groups
        ):
          self.storePropertyToInterpreter(
            interpreter,
            "phoenix.driver",
            "string",
            "org.apache.phoenix.jdbc.PhoenixDriver",
          )
          if "phoenix.hbase.client.retries.number" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "phoenix.hbase.client.retries.number", "string", "1"
            )
          if "phoenix.phoenix.query.numberFormat" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "phoenix.phoenix.query.numberFormat", "string", "#.#"
            )
          if "phoenix.user" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "phoenix.user", "string", "phoenixuser"
            )
          if "phoenix.password" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "phoenix.password", "string", ""
            )
          self.storePropertyToInterpreter(
            interpreter,
            "phoenix.url",
            "string",
            "jdbc:phoenix:"
            + params.hbase_zookeeper_quorum
            + ":"
            + params.zookeeper_znode_parent,
          )

          if "phoenix.splitQueries" not in interpreter["properties"]:
            self.storePropertyToInterpreter(
              interpreter, "phoenix.splitQueries", "string", "true"
            )

      elif (
        interpreter["group"] == "livy"
        and interpreter["name"] == "livy2"
        and "livy2" not in exclude_interpreter_autoconfig_list
      ):
        # Honor this Zeppelin setting if it exists
        if "zeppelin.livy.url" in params.config["configurations"]["zeppelin-site"]:
          interpreter["properties"]["zeppelin.livy.url"] = params.config[
            "configurations"
          ]["zeppelin-site"]["zeppelin.livy.url"]
        elif params.livy2_livyserver_host:
          self.storePropertyToInterpreter(
            interpreter,
            "zeppelin.livy.url",
            "string",
            params.livy2_livyserver_protocol
            + "://"
            + params.livy2_livyserver_host
            + ":"
            + params.livy2_livyserver_port,
          )
        else:
          del interpreter_settings[setting_key]

      elif (
        interpreter["group"] == "spark"
        and interpreter["name"] == "spark2"
        and "spark2" not in exclude_interpreter_autoconfig_list
      ):
        if "spark-env" in params.config["configurations"]:
          self.storePropertyToInterpreter(
            interpreter, "master", "string", "yarn-client"
          )
          self.storePropertyToInterpreter(
            interpreter, "SPARK_HOME", "string", params.spark_home
          )
        else:
          del interpreter_settings[setting_key]

    self.set_interpreter_settings(config_data)
    self.update_kerberos_properties()

  def storePropertyToInterpreter(
    self, interpreter, property_name, property_type, property_value, mode="set"
  ):
    if (
      property_name in interpreter["properties"]
      and "value" in interpreter["properties"][property_name]
    ):
      if mode == "set":
        interpreter["properties"][property_name]["value"] = property_value
      elif mode == "add":
        interpreter["properties"][property_name]["value"] += property_value
    else:
      interpreter["properties"][property_name] = {
        "name": property_name,
        "type": property_type,
        "value": property_value,
      }

  def create_interpreter_json(self):
    import interpreter_json_template
    import params

    if not self.load_interpreter_from_hdfs(params):
      interpreter_config = self.interpreter_config_path(params, prepare=True)
      legacy_config = os.path.join(params.zeppelin_conf_dir, "interpreter.json")
      if interpreter_config != legacy_config and os.path.isfile(legacy_config):
        interpreter_json = json.dumps(read_interpreter_configuration(legacy_config), indent=2)
      else:
        interpreter_json = interpreter_json_template.template
      File(
        interpreter_config,
        content=interpreter_json,
        owner=params.zeppelin_user,
        group=params.zeppelin_group,
        mode=0o640,
      )

      if params.conf_stored_in_hdfs:
        params.HdfsResource(
          self.get_zeppelin_conf_fs(params),
          type="file",
          action="create_on_execute",
          source=interpreter_config,
          owner=params.zeppelin_user,
          recursive_chown=True,
          recursive_chmod=True,
          replace_existing_files=True,
        )
        params.HdfsResource(None, action="execute")


if __name__ == "__main__":
  ZeppelinServer().execute()
